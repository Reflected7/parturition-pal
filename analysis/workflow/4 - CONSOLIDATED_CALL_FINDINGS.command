#!/bin/bash
set -euo pipefail
PARENT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
source "$PARENT/Other Files/DeepSqueak_System/_Workflow/runtime.sh"
SYSTEM="$PARENT/Other Files/DeepSqueak_System"
HELPER="$SYSTEM/_Workflow/Finalization/usv_workflow.py"
COMPLETED="$PARENT/Completed_Analyses"
trap 'status=$?; if [ "$status" -ne 0 ]; then echo "Step stopped. See the error above."; fi; read -r -p "Press Return to close..." _ || true' EXIT
SELECTED_FOLDER="$(osascript - "$COMPLETED" <<'APPLESCRIPT'
on run argv
set chosenFolder to choose folder with prompt "Choose ONE recording analysis folder inside Completed_Analyses" default location POSIX file (item 1 of argv)
return POSIX path of chosenFolder
end run
APPLESCRIPT
)" || exit 0
SELECTED_FOLDER="${SELECTED_FOLDER%/}"
matlab="$(parturition_matlab)"
export PARTURITION_FINALIZATION_SCRIPTS="$SYSTEM/_Workflow/Finalization"
export DEEPSQUEAK_ANALYSIS_FOLDER="$SELECTED_FOLDER"
python3 "$HELPER" organize "$SELECTED_FOLDER"
"$matlab" -batch "addpath(getenv('PARTURITION_FINALIZATION_SCRIPTS')); prepare_concatenated_export"
python3 "$HELPER" export "$SELECTED_FOLDER"
"$matlab" -batch "addpath(getenv('PARTURITION_FINALIZATION_SCRIPTS')); export_accepted_call_images"
python3 "$HELPER" seal "$SELECTED_FOLDER"

# Run call activity only after the existing Step 4 stages have completed.
# Reuse the folder already selected; no second folder selection is needed.
echo
echo "Creating call activity report and Prism tables..."
ACTIVITY_PY=""
for p in "$(command -v python3 2>/dev/null || true)" "$HOME/miniforge3/bin/python3" "$HOME/miniconda3/bin/python3" "$HOME/opt/anaconda3/bin/python3" "$HOME/anaconda3/bin/python3" /opt/anaconda3/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -n "$p" ] && [ -x "$p" ] && "$p" -c 'import sys; assert sys.version_info >= (3,7); import matplotlib' >/dev/null 2>&1; then ACTIVITY_PY="$p"; break; fi
done
ACTIVITY_STATUS=0
if [ -z "$ACTIVITY_PY" ]; then
  echo "Call activity reports were not created: Python 3 with matplotlib was not found."
  echo "The preceding Step 4 analyses have already completed."
  ACTIVITY_STATUS=1
else
  export MPLBACKEND=Agg
  if "$ACTIVITY_PY" - "$SELECTED_FOLDER" <<'PYCODE'
import os, sys, csv, re, math, tempfile, zipfile, datetime, traceback, subprocess
from pathlib import Path
from collections import defaultdict
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator, MaxNLocator

selected=Path(sys.argv[1]).expanduser().resolve()
if not selected.is_dir(): raise SystemExit('Selected folder does not exist: '+str(selected))
NS='http://graphpad.com/prism/Prism.htm'; ET.register_namespace('',NS)
messages=[]

def normalized(s):return re.sub(r'[^a-z0-9]','',s.lower())
def col(headers,*choices):
 d={normalized(h):h for h in headers if h}
 return next((d[normalized(c)] for c in choices if normalized(c) in d),None)
def parse_date(s):
 if not s:return None
 try:return datetime.datetime.fromisoformat(s.strip().replace('Z','+00:00'))
 except ValueError:return None
def fmt_duration(sec):
 ms=round(sec*1000);h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);s,ms=divmod(ms,1000)
 return '%02d:%02d:%02d.%03d'%(h,m,s,ms)
def fmt_clock(d):return d.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3] if d else 'Not available in source file'
def candidate_dir(path):
 # Candidate_Review takes precedence over similarly named folders higher up.
 for a in [path.parent]+list(path.parents):
  if a.name.casefold()=='candidate_review': return a
  if a==selected:break
 # Find the analysis root and its associated Candidate_Review, even when the
 # selected folder is inside that root.
 for a in [path.parent]+list(path.parents):
  if a.name.casefold().endswith(('_analysis','_manual_analysis')):
   return a/'Candidate_Review'
  if a==selected.parent: break
 return selected if selected.name.casefold()=='candidate_review' else selected/'Candidate_Review'

def parse_file(path):
 with path.open(encoding='utf-8-sig',newline='') as f:
  rd=csv.DictReader(f);h=rd.fieldnames or []
  sc=col(h,'Start_s','StartSeconds','CallStart_s','StartSec');dc=col(h,'ReviewDecision');ac=col(h,'SourceAudioFile','AudioFile','RecordingFile');rc=col(h,'RecordingStartDateTime');cc=col(h,'CallDateTime')
  accepted_only=('consolidated_call_findings' in path.name.casefold() or 'accepted_calls' in path.name.casefold())
  if not sc: raise ValueError('Start_s column missing')
  if not dc and not accepted_only: raise ValueError('ReviewDecision is missing; not assuming detector Accept means reviewed')
  groups=defaultdict(list);unreviewed=0;bad=[]
  for num,r in enumerate(rd,2):
   if dc:
    d=(r.get(dc) or '').strip().casefold()
    if d in ('rejected','reject','false','no','0'):continue
    if d not in ('accepted','accept','true','yes','1'):
     if d:bad.append('unknown review decision at row %d'%num)
     else:unreviewed+=1
     continue
   try:
    t=float(r[sc]);assert math.isfinite(t) and t>=0
   except Exception:bad.append('invalid accepted Start_s at row %d'%num);continue
   audio=(r.get(ac) or '').strip() if ac else ''
   groups[audio or '(audio filename not specified)'].append({'t':t,'record_start':(r.get(rc) or '').strip() if rc else '', 'call_clock':(r.get(cc) or '').strip() if cc else ''})
  if bad:raise ValueError('; '.join(bad[:3]))
  if unreviewed:messages.append('%s: %d unreviewed rows excluded.'%(path,unreviewed))
  return groups,2 if dc else 1

def discover():
 # A reviewed master and its consolidated / accepted exports often contain
 # the same calls under different source-audio names. Prefer the reviewed
 # master within each Candidate_Review folder, before grouping by audio.
 by_review_folder=defaultdict(list);found=defaultdict(list)
 for root,dirs,files in os.walk(selected,followlinks=False):
  dirs[:]=[d for d in dirs if not d.startswith('.') and not (Path(root)/d).is_symlink()]
  for f in files:
   low=f.casefold();path=Path(root)/f
   if path.is_symlink() or not low.endswith('.csv') or not ('reviewed' in low or 'consolidated_call_findings' in low or 'accepted_calls' in low):continue
   by_review_folder[str(candidate_dir(path))].append(path)
 for outdir,paths in sorted(by_review_folder.items()):
  reviewed=[p for p in paths if 'reviewed' in p.name.casefold()]
  masters=[p for p in reviewed if 'master' in p.name.casefold()]
  chosen=masters if masters else (reviewed if reviewed else paths)
  ignored=[p for p in paths if p not in chosen]
  if ignored and reviewed:
   print('Using reviewed master in %s; ignoring %d alternate export(s) to avoid counting the same calls twice.'%(outdir,len(ignored)),flush=True)
  for path in sorted(chosen):
   try:
    grouped,priority=parse_file(path)
    for audio,rows in grouped.items():
     found[(outdir,audio)].append({'path':path,'rows':rows,'priority':priority,'mtime':path.stat().st_mtime})
   except (OSError,UnicodeError,ValueError,csv.Error) as err:messages.append('Skipped %s: %s'%(path,err))
 return found

def clock_info(rows):
 starts={x['record_start'] for x in rows if x['record_start']}
 if len(starts)==1:
  base=parse_date(next(iter(starts)))
  if base:
   return (lambda r:base+datetime.timedelta(seconds=r['t'])),'RecordingStartDateTime + elapsed audio time; assumes continuous audio and an accurate recorder clock.'
 parsed=[parse_date(r['call_clock']) for r in rows]
 if all(parsed):return (lambda r:parse_date(r['call_clock'])),'CallDateTime values from the source file; recorder clock accuracy is not independently verified.'
 return (lambda r:None),'Clock times were unavailable or inconsistent in this file.'

def choose_bulk(rows):
 # Separate only groups divided by at least 30 min without an accepted call.
 # Require 80% of accepted calls and at least 10 to call a group the primary bulk.
 chunks=[];chunk=[rows[0]]
 for r in rows[1:]:
  if r['t']-chunk[-1]['t']>=1800: chunks.append(chunk);chunk=[r]
  else:chunk.append(r)
 chunks.append(chunk);big=max(chunks,key=len)
 return (big,chunks) if len(chunks)>1 and len(big)>=10 and len(big)/len(rows)>=.8 else (None,chunks)

def bin_data(rows,width):
 first=rows[0]['t'];last=rows[-1]['t'];span=last-first
 n=math.floor(span/width)+1
 if n>750000:raise ValueError('More than 750,000 bins; check for invalid time values')
 counts=[0]*n
 for r in rows: counts[int(math.floor((r['t']-first)/width))]+=1
 assert sum(counts)==len(rows)
 ends=[min((i+1)*width,span)/60 for i in range(n)]
 return span,ends,counts

def graph(rows,width,mouse,scenario,dst):
 span,x,y=bin_data(rows,width);fig,ax=plt.subplots(figsize=(9,2.3))
 # Bin is plotted at its ending time; final interval ends at the last call.
 ax.bar(x,y,width=(width/60)*.82,color='#245d82',linewidth=0,align='center')
 right=span/60
 if right>0:ax.set_xlim(0,right)
 else:ax.set_xlim(0,width/60)
 ymax=max(y);ax.set_ylim(0,max(ymax,1));ax.set_yticks(sorted(set([0, int(round(ymax/2)), int(ymax)])))
 ax.set_title('%s | %s | %s bins'%(mouse,scenario,'10-second' if width==10 else '1-minute'),loc='left',fontsize=10,fontweight='bold',pad=4)
 ax.set_ylabel('Accepted calls\nper bin',fontsize=8)
 ax.set_xlabel('Minutes since first call in this view (bin end)',fontsize=8)
 # One-minute ticks remain present. Label every minute when it is legible;
 # long timelines receive wider major-label spacing so Word remains readable.
 if right<=45: ax.xaxis.set_major_locator(MultipleLocator(1))
 elif right<=120:ax.xaxis.set_major_locator(MultipleLocator(10));ax.xaxis.set_minor_locator(MultipleLocator(1))
 elif right<=600:ax.xaxis.set_major_locator(MultipleLocator(60));ax.xaxis.set_minor_locator(MultipleLocator(1))
 else:ax.xaxis.set_major_locator(MaxNLocator(nbins=8));ax.xaxis.set_minor_locator(MultipleLocator(1))
 ax.tick_params(axis='x',labelsize=6,length=2);ax.tick_params(axis='x',which='minor',length=1);ax.tick_params(axis='y',labelsize=7)
 ax.grid(axis='y',alpha=.22);ax.spines['top'].set_visible(False);ax.spines['right'].set_visible(False)
 fig.tight_layout(pad=.7);fig.savefig(str(dst),dpi=180,facecolor='white');plt.close(fig)
 return max(y)

def e(parent,name,text=None,**attributes):
 p=ET.SubElement(parent,'{%s}%s'%(NS,name),{k:str(v) for k,v in attributes.items()})
 if text is not None:p.text=str(text)
 return p
def pzfx(path,rows,mouse):
 root=ET.Element('{%s}GraphPadPrismFile'%NS,{'PrismXMLVersion':'5.00'})
 c=e(root,'Created');e(c,'OriginalVersion',CreatedByProgram='USV Call Activity',CreatedByVersion='2.0',DateTime=datetime.datetime.now().isoformat(timespec='seconds'))
 s=e(root,'InfoSequence');e(s,'Ref',ID='Info0');i=e(root,'Info',ID='Info0');e(i,'Title',mouse+' call activity');e(i,'Notes','Full accepted-call range. Each X value is minutes after the first accepted call, at the end of the bin. Final bin is partial. Zero counts are included. One bin includes the final accepted call. Each Y value is the total accepted calls in that bin. These are data tables; graphs can be created in Prism.')
 seq=e(root,'TableSequence',Selected='1')
 for n in range(2):e(seq,'Ref',ID='Table%d'%n,Selected='1' if n==0 else '0')
 for n,w in enumerate((10,60)):
  span,x,counts=bin_data(rows,w); table=e(root,'Table',ID='Table%d'%n,TableType='XY',XFormat='numbers',YFormat='replicates',Replicates='1')
  e(table,'Title',mouse+' - '+('10 seconds' if w==10 else '1 minute')+' - full range')
  a=e(table,'XColumn',Width='120',Decimals='6',Subcolumns='1');e(a,'Title','Time since first accepted call (minutes; bin end)');a=e(a,'Subcolumn')
  b=e(table,'YColumn',Width='120',Decimals='0',Subcolumns='1');e(b,'Title','Accepted calls per '+('10 seconds' if w==10 else 'minute'));b=e(b,'Subcolumn')
  for xx,yy in zip(x,counts):e(a,'d','%.9f'%xx);e(b,'d',yy)
 ET.ElementTree(root).write(str(path),encoding='utf-8',xml_declaration=True)

def para(txt,style=None):
 pp='<w:pPr><w:pStyle w:val="%s"/></w:pPr>'%style if style else ''
 return '<w:p>'+pp+'<w:r><w:t xml:space="preserve">'+escape(str(txt))+'</w:t></w:r></w:p>'
def tab(rows):
 out=['<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/></w:tblPr>']
 for row in rows:
  out.append('<w:tr>')
  for val in row:out.append('<w:tc><w:tcPr><w:tcW w:w="4000" w:type="dxa"/></w:tcPr>'+para(val)+'</w:tc>')
  out.append('</w:tr>')
 return ''.join(out)+'</w:tbl>'
def pic(rid,i):
 return '''<w:p><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="6126480" cy="1565650"/><wp:docPr id="%d" name="Call activity graph %d"/><a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:nvPicPr><pic:cNvPr id="0" name="Call activity graph"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="6126480" cy="1565650"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'''%(i,i,rid)
def docx(path,mouse,audio,source,rows,bulk,chunks,extra_notes,tmp):
 clock,clock_note=clock_info(rows);span=rows[-1]['t']-rows[0]['t'];max10=graph(rows,10,mouse,'Full accepted-call range',tmp/'full10.png');max60=graph(rows,60,mouse,'Full accepted-call range',tmp/'full60.png')
 images=[tmp/'full10.png',tmp/'full60.png']
 out=[para(mouse+' call activity report','Title'),para('Full accepted-call timeline and focused activity view','Subtitle'),
      para('This report summarizes %d manually accepted calls from %s.'%(len(rows),audio)),para('Full accepted-call range','Heading1'),
      tab([['First accepted call, recorder clock',fmt_clock(clock(rows[0]))],['Last accepted call, recorder clock',fmt_clock(clock(rows[-1]))],['Elapsed time, first to last',fmt_duration(span)+' (%.3f minutes)'%(span/60)],['Accepted calls',str(len(rows))],['Maximum per 10-second bin',str(max10)],['Maximum per 1-minute bin',str(max60)]]),
      para('Clock basis: '+clock_note),para('Each bar is the total accepted calls in a non-overlapping bin, plotted at the bin end. Time zero is the first accepted call in the view. The final bin ends at the last call and may be shorter than the stated width.'),pic('rId2',1),pic('rId3',2)]
 if bulk:
  bspan=bulk[-1]['t']-bulk[0]['t'];outside=[r for r in rows if r['t']<bulk[0]['t'] or r['t']>bulk[-1]['t']];before=[r for r in outside if r['t']<bulk[0]['t']];after=[r for r in outside if r['t']>bulk[-1]['t']]
  b10=graph(bulk,10,mouse,'Primary bulk',tmp/'bulk10.png');b60=graph(bulk,60,mouse,'Primary bulk',tmp/'bulk60.png');images.extend([tmp/'bulk10.png',tmp/'bulk60.png'])
  out.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
  out += [para('Primary bulk of accepted calls','Heading1'),
    para('A focused view is shown because accepted calls form groups separated by at least 30 minutes without an accepted call, and the largest group contains at least 10 calls and 80% of all accepted calls. This is an exploratory grouping rule, not a biological determination. The full view above retains every accepted call.'),
    tab([['Start of primary bulk, recorder clock',fmt_clock(clock(bulk[0]))],['End of primary bulk, recorder clock',fmt_clock(clock(bulk[-1]))],['Bulk elapsed time',fmt_duration(bspan)+' (%.3f minutes)'%(bspan/60)],['Calls in primary bulk',str(len(bulk))+' of '+str(len(rows))],['Accepted calls outside primary bulk',str(len(outside))+' ('+str(len(before))+' before; '+str(len(after))+' after)'],['Maximum per 10-second bin',str(b10)],['Maximum per 1-minute bin',str(b60)]]),
    para('The isolated calls remain accepted. The bulk graphs reset time zero to the first call in the primary bulk.'),pic('rId4',3),pic('rId5',4),para('Accepted calls outside primary bulk','Heading2')]
  for r in outside[:30]:out.append(para('Recorder clock: '+fmt_clock(clock(r))+' | elapsed in audio: '+fmt_duration(r['t'])))
  if len(outside)>30:out.append(para('Additional outside calls: '+str(len(outside)-30)+'. All are present in the full-range Prism tables.'))
 else:
  out.extend([para('Primary bulk check','Heading1'),para('No separate primary bulk met the report rule. All accepted calls are included in the graphs above. The rule looks for groups separated by at least 30 minutes without an accepted call; a focused group must contain at least 10 calls and 80% of accepted calls.')])
 out += [para('Interpretation and source','Heading1'),para('Call bursts and long gaps may help identify periods for review. They do not establish individual pup identity, birth time, or whether additional pups were born. A gap means no accepted detection in this file; it does not prove silence.'),para('Source file: '+str(source))]
 for note in extra_notes:out.append(para(note))
 document='''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"><w:body>'''+''.join(out)+'''<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="650" w:right="600" w:bottom="650" w:left="600" w:header="300" w:footer="300" w:gutter="0"/></w:sectPr></w:body></w:document>'''
 styles='''<?xml version="1.0" encoding="UTF-8"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:pPr><w:spacing w:after="70"/></w:pPr><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:sz w:val="19"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Subtitle"><w:name w:val="Subtitle"/><w:basedOn w:val="Normal"/><w:rPr><w:color w:val="516477"/><w:sz w:val="21"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="180" w:after="80"/></w:pPr><w:rPr><w:b/><w:color w:val="20466B"/><w:sz w:val="24"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/></w:pPr><w:rPr><w:b/><w:sz w:val="20"/></w:rPr></w:style><w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="4" w:color="BCCAD5"/><w:left w:val="single" w:sz="4" w:color="BCCAD5"/><w:bottom w:val="single" w:sz="4" w:color="BCCAD5"/><w:right w:val="single" w:sz="4" w:color="BCCAD5"/><w:insideH w:val="single" w:sz="4" w:color="D6DFE6"/><w:insideV w:val="single" w:sz="4" w:color="D6DFE6"/></w:tblBorders></w:tblPr></w:style></w:styles>'''
 ct='''<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>'''
 rel='''<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'''
 relationships='''<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'''+''.join('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/figure%d.png"/>'%(j+2,j+1) for j in range(len(images)))+'</Relationships>'
 with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
  for n,data in [('[Content_Types].xml',ct),('_rels/.rels',rel),('word/document.xml',document),('word/styles.xml',styles),('word/_rels/document.xml.rels',relationships)]:z.writestr(n,data)
  for j,image in enumerate(images):z.write(image,'word/media/figure%d.png'%(j+1))

def select_one_recording(options):
 # Never combine distinct source audio files merely because their mouse IDs match.
 if len(options)==1:return options[0]
 if os.environ.get('USV_INTERNAL_TEST')=='1':
  choice=os.environ.get('USV_TEST_SELECT','')
  if choice.isdigit() and 1<=int(choice)<=len(options):return options[int(choice)-1]
  raise RuntimeError('Multiple recordings were found. The test must select one explicitly.')
 labels=[]
 for i,((outdir,audio),candidates) in enumerate(options,1):
  source=candidates[0]['path'];n=len(candidates[0]['rows'])
  labels.append('%d. %s | %d accepted calls | %s'%(i,audio,n,source))
 applescript="""on run argv
 set options to {}
 repeat with entry in argv
  set end of options to contents of entry
 end repeat
 set picked to choose from list options with title "Select one recording" with prompt "This folder contains more than one recording. Select one for this report:" without multiple selections allowed
 if picked is false then return ""
 return item 1 of picked
end run"""
 result=subprocess.run(['/usr/bin/osascript','-']+labels,input=applescript,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 if result.returncode!=0:raise RuntimeError('Could not show recording selection: '+result.stderr.strip())
 picked=result.stdout.strip()
 if not picked:return None
 match=re.match(r'^(\d+)\.',picked)
 if not match or not 1<=int(match.group(1))<=len(options):raise RuntimeError('Could not identify selected recording.')
 return options[int(match.group(1))-1]

def run():
 print('Searching selected folder:',selected,flush=True);found=discover();print('Recording groups found:',len(found),flush=True)
 options=[]
 for (outdir,audio),candidates in sorted(found.items()):
  candidates.sort(key=lambda x:(x['priority'],x['mtime'],str(x['path'])),reverse=True)
  count=len(candidates[0]['rows'])
  if count<10:messages.append(audio+': '+str(count)+' accepted calls; below the minimum of 10.')
  else:options.append(((outdir,audio),candidates))
 for msg in messages:print('NOTE:',msg)
 if not options:
  print('No report was generated. Select a recording folder containing a reviewed CSV with at least 10 accepted calls.');return
 chosen=select_one_recording(options)
 if chosen is None:
  print('No recording selected. Nothing was generated.');return
 (outdir,audio),candidates=chosen;c=candidates[0];rows=sorted(c['rows'],key=lambda r:r['t']);notes=[]
 if len(candidates)>1:notes.append('Multiple possible source files were found. This report used '+str(c['path'])+'. Other files: '+', '.join(str(x['path']) for x in candidates[1:])+'. Check that the chosen review is current.')
 if len({r['t'] for r in rows})<len(rows):notes.append('Identical call onset times were retained; check the review for duplicate detections if needed.')
 m=re.search(r'(?i)(?<![A-Z0-9])(\d{2}AF\d{2,})(?![A-Z0-9])',audio+' '+str(c['path'])+' '+outdir)
 mouse=m.group(1).upper() if m else Path(audio).stem
 if not m:notes.append('No mouse ID in the format 26AF34 was found; recording name was used.')
 mouse=re.sub(r'[^A-Za-z0-9_.-]+','_',mouse)[:90] or 'Recording'
 bulk,chunks=choose_bulk(rows);out=Path(outdir);out.mkdir(parents=True,exist_ok=True)
 stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f');stem=mouse+'_Call_Activity_'+stamp;report=out/(stem+'.docx');prism=out/(stem+'.pzfx')
 try:
  with tempfile.TemporaryDirectory(prefix='usv_call_') as td:docx(report,mouse,audio,c['path'],rows,bulk,chunks,notes,Path(td))
  pzfx(prism,rows,mouse)
 except Exception:
  for path in (report,prism):
   if path.exists():path.unlink()
  raise
 print('\nMouse:',mouse,'| Accepted calls:',len(rows),'| Bulk:',len(bulk) if bulk else 'no separate bulk')
 print('Word report:',report,'\nPrism data:',prism,flush=True)
 print('\nFinished: one Word report and one Prism file. Prism contains two full-range data tables.')

try:run()
except Exception:traceback.print_exc();sys.exit(1)
PYCODE
  then
    echo "Call activity step finished."
  else
    ACTIVITY_STATUS=$?
    echo "Call activity reports were not completed. See the error above."
    echo "The preceding Step 4 analyses have already completed."
  fi
fi
open -R "$SELECTED_FOLDER/Candidate_Review/ACCEPTED_CALLS.csv"
exit "$ACTIVITY_STATUS"
