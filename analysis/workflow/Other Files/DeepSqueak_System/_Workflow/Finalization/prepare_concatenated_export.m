function prepare_concatenated_export()
% Use MATLAB audioinfo for large RIFF/RF64 recordings without original segments.
root = getenv('DEEPSQUEAK_ANALYSIS_FOLDER');
if isempty(root) || ~isfolder(root), error('Selected analysis folder missing.'); end
if isfile(fullfile(root,'Logs','recording_manifest.json')), return; end
raw = dir(fullfile(root,'Raw_Audio_Files','*'));
for k=1:numel(raw)
    [~,~,ext] = fileparts(raw(k).name);
    if ~raw(k).isdir && strcmpi(ext,'.wav'), return; end
end
master = fullfile(root,'Candidate_Review','Analysis_Output','batch_call_locations_master.csv');
opts = detectImportOptions(master);
opts = setvartype(opts,'SourceAudioFile','string');
T = readtable(master,opts);
names = unique(string(T.SourceAudioFile));
if numel(names)>1, error('Concatenated-only export requires one recording per analysis folder.'); end
files = dir(fullfile(root,'**','*'));
isWav = false(size(files));
for k=1:numel(files)
    [~,~,ext] = fileparts(files(k).name);
    isWav(k) = ~files(k).isdir && strcmpi(ext,'.wav') && ~contains(files(k).folder,[filesep 'Raw_Audio_Files']);
end
files = files(isWav);
if isempty(files), error('No concatenated WAV found inside this analysis folder.'); end
match = [];
if numel(names)==1, match = find(string({files.name})==names(1)); end
if numel(match)==1
    selected = files(match);
else
    labels = strings(numel(files),1);
    for k=1:numel(files), labels(k)=string(fullfile(files(k).folder,files(k).name)); end
    [chosen,okay] = listdlg('PromptString','Choose the concatenated WAV used for these detections:', ...
        'ListString',cellstr(labels),'SelectionMode','single','ListSize',[700 300]);
    if ~okay, error('Cancelled. No export performed.'); end
    selected = files(chosen);
    if numel(names)==1 && string(selected.name)~=names(1)
        answer = questdlg(sprintf('The candidate table names %s. You selected %s. Continue only if this is the SAME recording with a changed filename.', ...
            names(1),selected.name),'Confirm recording identity','Cancel','Same recording','Cancel');
        if ~strcmp(answer,'Same recording'), error('Cancelled. No export performed.'); end
    end
end
path = fullfile(selected.folder,selected.name);
info = audioinfo(path);
if info.SampleRate~=384000 || info.NumChannels~=1 || info.BitsPerSample~=16 || info.TotalSamples<=0
    error('Expected nonempty 384000-Hz mono 16-bit source audio.');
end
if selected.bytes < double(info.TotalSamples)*2, error('Concatenated WAV appears truncated.'); end
relative = path(numel(root)+2:end);
metadata = struct('relative_path',relative,'sample_rate',info.SampleRate,'frames',info.TotalSamples, ...
    'channels',info.NumChannels,'bits',info.BitsPerSample,'size_bytes',selected.bytes);
logs = fullfile(root,'Logs'); if ~isfolder(logs), mkdir(logs); end
temporary = [tempname(logs) '.json'];
f = fopen(temporary,'w'); if f<0, error('Cannot save concatenated recording metadata.'); end
try
    fprintf(f,'%s',jsonencode(metadata)); fclose(f); f=-1;
    [okay,msg]=movefile(temporary,fullfile(logs,'concatenated_audio_info.json'),'f');
    if ~okay, error('%s',msg); end
catch ME
    if f>=0, fclose(f); end
    if isfile(temporary), delete(temporary); end
    rethrow(ME);
end
fprintf('Concatenated-only source: %s. Original segments unavailable; cleanup will be disabled.\n',selected.name);
end
