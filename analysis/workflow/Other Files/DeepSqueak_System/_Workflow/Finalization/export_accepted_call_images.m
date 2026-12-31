function export_accepted_call_images()
% Export reproducible MATLAB spectrogram figures, one per accepted CallID.
% No UI controls or desktop contents are captured in these images.
runFolder = getenv('DEEPSQUEAK_ANALYSIS_FOLDER');
if isempty(runFolder) || ~isfolder(runFolder), error('Analysis folder missing.'); end
csvPath = fullfile(runFolder, 'Candidate_Review', 'ACCEPTED_CALLS.csv');
opts = detectImportOptions(csvPath);
opts = setvartype(opts,{'CallID','SourceAudioFile','AnalysisAudioFile','CallDateTime','ScreenshotFile'},'string');
opts = setvartype(opts,{'Start_s','Duration_ms','LowFreq_kHz','HighFreq_kHz','Bandwidth_kHz','CenterFreq_kHz'},'double');
T = readtable(csvPath,opts);
manifest = jsondecode(fileread(fullfile(runFolder, 'Logs', 'recording_manifest.json')));
imageFolder = fullfile(runFolder, 'Candidate_Review', 'Accepted_Call_Images');
if ~isfolder(imageFolder), mkdir(imageFolder); end
fs = double(manifest.sample_rate);
for k = 1:height(T)
    row = T(k,:);
    a = double(row.Start_s);
    duration = double(row.Duration_ms)/1000;
    first = max(0, floor((a-0.150)*fs));
    last = min(double(manifest.total_samples), ceil((a+duration+0.150)*fs));
    [~,name,ext] = fileparts(char(row.AnalysisAudioFile));
    audioPath = fullfile(runFolder, 'Candidate_Review', 'Analysis_Output', [name ext]);
    if ~isfile(audioPath)
        audioPath = fullfile(runFolder, 'Analysis_Output', [name ext]);
    end
    if isfield(manifest,'mode') && strcmp(manifest.mode,'concatenated_only')
        audioPath = fullfile(runFolder,char(manifest.audio_relative_path));
        if ~isfile(audioPath), error('The only source audio is missing: %s',audioPath); end
    end
    if isfile(audioPath)
        y = audioread(audioPath, [first+1 last]);
        if size(y,1) ~= last-first, error('Audio window is truncated for %s.',row.CallID); end
        origin = first/fs;
    else
        % After cleanup only accepted original segments remain. Crop optional
        % padding to the retained span, including both segments for a crossing call.
        [y,origin] = read_retained(runFolder, manifest, a, duration, first, last);
    end
    if size(y,2) > 1, y = mean(y,2); end
    windowLength = min(2048, max(128, floor(numel(y)/4)));
    windowLength = max(64, 2^floor(log2(windowLength)));
    if numel(y) < windowLength, error('Audio window too short for %s.', row.CallID); end
    [s,f,t] = spectrogram(y,windowLength,floor(windowLength*0.85),max(2048,2^nextpow2(windowLength)),fs);
    fig = figure('Visible','off','Color','w','Position',[100 100 1400 700]);
    guard = onCleanup(@() close(fig));
    ax = axes('Parent',fig,'Position',[0.08 0.13 0.83 0.72]);
    imagesc(ax,origin+t,f/1000,20*log10(abs(s)+eps));
    axis(ax,'xy');
    ylim(ax,[max(0,double(row.LowFreq_kHz)-20),min(fs/2000,double(row.HighFreq_kHz)+20)]);
    xlabel(ax,'Time since recording began (s)'); ylabel(ax,'Frequency (kHz)');
    colormap(ax,parula(256)); colorbar(ax);
    hold(ax,'on');
    rectangle(ax,'Position',[a,double(row.LowFreq_kHz),duration,double(row.Bandwidth_kHz)],'EdgeColor','r','LineWidth',1.5);
    hold(ax,'off');
    clockLabel = row.CallDateTime;
    if ismissing(clockLabel) || strlength(clockLabel)==0, clockLabel = "Clock time unavailable"; end
    title(ax,{sprintf('%s | %s | %s',row.CallID,clockLabel,row.SourceAudioFile), ...
        sprintf('Accepted | %.2f ms | %.2f-%.2f kHz | Center %.2f kHz',double(row.Duration_ms),double(row.LowFreq_kHz),double(row.HighFreq_kHz),double(row.CenterFreq_kHz))},'Interpreter','none');
    output = fullfile(runFolder, char(row.ScreenshotFile));
    temporary = [tempname(imageFolder) '.png'];
    try
        exportgraphics(fig,temporary,'Resolution',180);
        [ok,msg] = movefile(temporary,output,'f');
        if ~ok, error('%s',msg); end
    catch ME
        if isfile(temporary), delete(temporary); end
        rethrow(ME);
    end
    clear guard;
    fprintf('Saved accepted-call image %d/%d: %s\n',k,height(T),output);
end
fprintf('MATLAB accepted-call image export complete: %d images.\n',height(T));
end

function [y,origin] = read_retained(root, manifest, startTime, duration, first, last)
fs = double(manifest.sample_rate);
segments = manifest.segments;
callFirst = round(startTime*fs);
callLast = ceil((startTime+duration)*fs-1e-4);
used = false(numel(segments),1);
for j = 1:numel(segments)
    lo = double(segments(j).start_sample); hi = lo+double(segments(j).frames);
    used(j) = lo < callLast && hi > callFirst;
end
indices = find(used);
if isempty(indices), error('Cannot map accepted call to retained recordings.'); end
first = max(first,double(segments(indices(1)).start_sample));
tail = segments(indices(end));
last = min(last,double(tail.start_sample)+double(tail.frames));
y = zeros(last-first,1); origin = first/fs;
for j = indices(:)'
    segment = segments(j);
    lo = double(segment.start_sample); hi = lo+double(segment.frames);
    a = max(first,lo); b = min(last,hi);
    if a >= b, continue; end
    audioPath = fullfile(root,char(segment.raw_path));
    if ~isfile(audioPath), error('Retained original missing: %s',audioPath); end
    part = audioread(audioPath,[a-lo+1 b-lo]);
    if size(part,2)>1, part=mean(part,2); end
    y(a-first+1:b-first) = part;
end
end
