function review_candidate_calls()
% Lightweight YOLO R3 candidate reviewer.
% Avoids DeepSqueak GUI CalculateStats/loadcalls failures.

clc;

analysisFolder = getenv('DEEPSQUEAK_ANALYSIS_FOLDER');

if isempty(analysisFolder) || ~isfolder(analysisFolder)
    error('Selected analysis folder was not supplied or does not exist.');
end

if isfile(fullfile(analysisFolder, 'Logs', 'cleanup_complete.json'))
    error('This recording has been cleaned. Full-session review is unavailable; use the accepted-call images and retained original recordings.');
end
masterCsv = fullfile(analysisFolder, 'Candidate_Review', 'Analysis_Output', 'batch_call_locations_master.csv');
if ~isfile(masterCsv)
    masterCsv = fullfile(analysisFolder, 'Analysis_Output', 'batch_call_locations_master.csv');
end
if ~isfile(masterCsv)
    error('Choose ONE recording analysis folder containing Analysis_Output.');
end
T = read_usv_table(masterCsv);
reviewFolder = fullfile(analysisFolder, 'Candidate_Review');
if ~isfolder(reviewFolder), mkdir(reviewFolder); end
reviewCsv = fullfile(reviewFolder, 'batch_call_locations_master_REVIEWED.csv');
if isfile(reviewCsv)
    R = read_usv_table(reviewCsv);
    if height(R) ~= height(T) || ~all(ismember({'SourceAudioFile','Start_s','Duration_ms','LowFreq_kHz','HighFreq_kHz'}, R.Properties.VariableNames))
        error('Saved review does not match the master candidates. Existing decisions were left unchanged.');
    end
    % Direct bounded differences avoid CSV-decimal and sample-bin rounding
    % failures. Every master and reviewed row must have one unique match.
    numericKeys = {'Start_s','Duration_ms','LowFreq_kHz','HighFreq_kHz'};
    tolerances = [0.0001 0.0001 0.000001 0.000001];
    match = zeros(height(T), 1);
    for row = 1:height(T)
        candidates = string(R.SourceAudioFile) == string(T.SourceAudioFile(row));
        if ismember('Detector', T.Properties.VariableNames) ~= ismember('Detector', R.Properties.VariableNames)
            error('Saved review is missing detector identity. Existing decisions were left unchanged.');
        end
        if ismember('Detector', T.Properties.VariableNames)
            candidates = candidates & string(R.Detector) == string(T.Detector(row));
        end
        for key = 1:numel(numericKeys)
            valuesR = R.(numericKeys{key}); valuesT = T.(numericKeys{key});
            candidates = candidates & abs(valuesR - valuesT(row)) <= tolerances(key);
        end
        found = find(candidates);
        if numel(found) ~= 1
            error('Saved review candidates differ or match ambiguously. Existing decisions were left unchanged. Run Step 4 to obtain the mismatch details.');
        end
        match(row) = found;
    end
    if numel(unique(match)) ~= height(T)
        error('Saved review candidates do not match one-to-one. Existing decisions were left unchanged.');
    end
    if ismember('ReviewDecision', R.Properties.VariableNames), T.ReviewDecision = string(R.ReviewDecision(match)); end
    if ismember('ReviewNotes', R.Properties.VariableNames), T.ReviewNotes = string(R.ReviewNotes(match)); end
end
if height(T) == 0
    T.ReviewDecision = strings(0,1); T.ReviewNotes = strings(0,1);
    writetable(T, reviewCsv);
    msgbox('Zero candidates. Review saved; Step 4 can export an empty accepted-call file.', 'USV review');
    return;
end

required = {'SourceAudioFile','Detector','Start_s','LowFreq_kHz', ...
    'HighFreq_kHz','Duration_ms','Score'};

missing = setdiff(required, T.Properties.VariableNames);

if ~isempty(missing)
    error('CSV is missing required column(s): %s', strjoin(missing, ', '));
end

detectorWanted = "2025.02.18.Mouse.YoloR3";
T = T(string(T.Detector) == detectorWanted, :);

if isempty(T)
    error('No Mouse YOLO R3 candidates were found.');
end

wavMatches = dir(fullfile(analysisFolder, '**', '*.wav'));
keep = true(size(wavMatches));

for k = 1:numel(wavMatches)
    if contains(wavMatches(k).folder, 'Raw_Audio_Files')
        keep(k) = false;
    end
end

wavMatches = wavMatches(keep);

if isempty(wavMatches)
    error('No concatenated WAV was found under: %s', analysisFolder);
end

audioNames = unique(string(T.SourceAudioFile), 'stable');

selectedWav = [];

for k = 1:numel(wavMatches)
    if any(string(wavMatches(k).name) == audioNames)
        selectedWav = wavMatches(k);
        break;
    end
end

if isempty(selectedWav)
    if numel(wavMatches) == 1
        selectedWav = wavMatches(1);
    else
        names = string({wavMatches.name});
        [selection, okay] = listdlg( ...
            'PromptString', 'Choose the concatenated recording:', ...
            'SelectionMode', 'single', ...
            'ListString', cellstr(names), ...
            'ListSize', [550 300]);

        if ~okay
            return;
        end

        selectedWav = wavMatches(selection);
    end
end

audioPath = fullfile(selectedWav.folder, selectedWav.name);
audioInfo = audioinfo(audioPath);
fs = audioInfo.SampleRate;

matchingRows = T(string(T.SourceAudioFile) == string(selectedWav.name), :);

if ~isempty(matchingRows)
    T = matchingRows;
end

T = sortrows(T, 'Start_s');

if ~ismember('ReviewDecision', T.Properties.VariableNames)
    T.ReviewDecision = repmat("Unreviewed", height(T), 1);
else
    T.ReviewDecision = string(T.ReviewDecision);
end

if ~ismember('ReviewNotes', T.Properties.VariableNames)
    T.ReviewNotes = repmat("", height(T), 1);
else
    T.ReviewNotes = string(T.ReviewNotes);
end

reviewFolder = fullfile(analysisFolder, 'Candidate_Review');

if ~isfolder(reviewFolder)
    mkdir(reviewFolder);
end

reviewCsv = fullfile(reviewFolder, ...
    'batch_call_locations_master_REVIEWED.csv');

index = find(ismissing(T.ReviewDecision) | lower(T.ReviewDecision) == "unreviewed" | strlength(T.ReviewDecision) == 0, 1);
if isempty(index), index = 1; end
paddingSeconds = 0.150;

fig = figure( ...
    'Name', 'Mouse YOLO R3 Candidate Review', ...
    'NumberTitle', 'off', ...
    'MenuBar', 'none', ...
    'ToolBar', 'figure', ...
    'Units', 'normalized', ...
    'Position', [0.05 0.08 0.90 0.84], ...
    'CloseRequestFcn', @closeReviewer);

ax = axes( ...
    'Parent', fig, ...
    'Units', 'normalized', ...
    'Position', [0.07 0.27 0.88 0.66]);

statusText = uicontrol( ...
    'Parent', fig, ...
    'Style', 'text', ...
    'Units', 'normalized', ...
    'Position', [0.07 0.205 0.88 0.045], ...
    'HorizontalAlignment', 'left', ...
    'FontSize', 12);

notesEdit = uicontrol( ...
    'Parent', fig, ...
    'Style', 'edit', ...
    'Units', 'normalized', ...
    'Position', [0.07 0.145 0.88 0.045], ...
    'HorizontalAlignment', 'left', ...
    'Callback', @saveNote);

uicontrol('Parent', fig, 'Style', 'pushbutton', ...
    'String', 'Previous', ...
    'Units', 'normalized', ...
    'Position', [0.07 0.06 0.11 0.06], ...
    'Callback', @previousCall);

uicontrol('Parent', fig, 'Style', 'pushbutton', ...
    'String', 'Play slowed 10x', ...
    'Units', 'normalized', ...
    'Position', [0.20 0.06 0.14 0.06], ...
    'Callback', @playCall);

uicontrol('Parent', fig, 'Style', 'pushbutton', ...
    'String', 'Accept', ...
    'Units', 'normalized', ...
    'Position', [0.36 0.06 0.11 0.06], ...
    'Callback', @(~,~) setDecision("Accepted"));

uicontrol('Parent', fig, 'Style', 'pushbutton', ...
    'String', 'Reject', ...
    'Units', 'normalized', ...
    'Position', [0.49 0.06 0.11 0.06], ...
    'Callback', @(~,~) setDecision("Rejected"));

uicontrol('Parent', fig, 'Style', 'pushbutton', ...
    'String', 'Unreviewed', ...
    'Units', 'normalized', ...
    'Position', [0.62 0.06 0.11 0.06], ...
    'Callback', @(~,~) setDecision("Unreviewed"));

uicontrol('Parent', fig, 'Style', 'pushbutton', ...
    'String', 'Next', ...
    'Units', 'normalized', ...
    'Position', [0.75 0.06 0.09 0.06], ...
    'Callback', @nextCall);

uicontrol('Parent', fig, 'Style', 'pushbutton', ...
    'String', 'Save CSV', ...
    'Units', 'normalized', ...
    'Position', [0.86 0.06 0.09 0.06], ...
    'Callback', @saveReview);

set(fig, 'WindowKeyPressFcn', @keyPress);
showCall();

    function showCall()
        row = T(index, :);

        startTime = double(row.Start_s);
        duration = double(row.Duration_ms) / 1000;
        segmentStart = max(0, startTime - paddingSeconds);
        segmentEnd = min(audioInfo.Duration, ...
            startTime + duration + paddingSeconds);

        firstSample = max(1, floor(segmentStart * fs) + 1);
        lastSample = min(audioInfo.TotalSamples, ceil(segmentEnd * fs));

        y = audioread(audioPath, [firstSample lastSample]);

        if size(y, 2) > 1
            y = mean(y, 2);
        end

        windowLength = min(2048, max(128, floor(numel(y) / 4)));
        windowLength = max(64, 2^floor(log2(windowLength)));
        overlap = floor(windowLength * 0.85);
        nfft = max(2048, 2^nextpow2(windowLength));

        [s, f, t] = spectrogram(y, windowLength, overlap, nfft, fs);
        powerDb = 20 * log10(abs(s) + eps);

        imagesc(ax, segmentStart + t, f / 1000, powerDb);
        axis(ax, 'xy');
        ylim(ax, [max(0, double(row.LowFreq_kHz) - 20), ...
            min(fs / 2000, double(row.HighFreq_kHz) + 20)]);
        xlabel(ax, 'Time (seconds)');
        ylabel(ax, 'Frequency (kHz)');

        hold(ax, 'on');
        rectangle(ax, ...
            'Position', [startTime, double(row.LowFreq_kHz), ...
            duration, double(row.HighFreq_kHz) - double(row.LowFreq_kHz)], ...
            'EdgeColor', 'r', ...
            'LineWidth', 2);
        hold(ax, 'off');

        decision = string(T.ReviewDecision(index));
        score = double(T.Score(index));

        title(ax, sprintf( ...
            'Candidate %d of %d | %.3f s | Score %.3f | %s', ...
            index, height(T), startTime, score, decision));

        sourceName = string(row.SourceAudioFile);
        clock = "Unknown";
        if ismember('OriginalSourceAudioFile', T.Properties.VariableNames), sourceName = string(row.OriginalSourceAudioFile); end
        if ismember('CallDateTime', T.Properties.VariableNames), clock = string(row.CallDateTime); end
        set(statusText, 'String', sprintf( ...
            '%s | %s | Candidate %d/%d | %s', ...
            sourceName, clock, index, height(T), decision));

        set(notesEdit, 'String', char(T.ReviewNotes(index)));
        drawnow;
    end

    function setDecision(value)
        saveNote();
        T.ReviewDecision(index) = value;
        saveReview();

        if index < height(T)
            index = index + 1;
        end

        showCall();
    end

    function previousCall(~,~)
        saveNote();
        index = max(1, index - 1);
        showCall();
    end

    function nextCall(~,~)
        saveNote();
        index = min(height(T), index + 1);
        showCall();
    end

    function playCall(~,~)
        row = T(index, :);
        startTime = max(0, double(row.Start_s) - 0.030);
        duration = double(row.Duration_ms) / 1000 + 0.060;
        endTime = min(audioInfo.Duration, startTime + duration);

        firstSample = max(1, floor(startTime * fs) + 1);
        lastSample = min(audioInfo.TotalSamples, ceil(endTime * fs));

        y = audioread(audioPath, [firstSample lastSample]);

        if size(y, 2) > 1
            y = mean(y, 2);
        end

        y = y ./ max(abs(y) + eps);
        player = audioplayer(y, round(fs / 10));
        playblocking(player);
    end

    function saveNote(~,~)
        T.ReviewNotes(index) = string(get(notesEdit, 'String'));
    end

    function saveReview(~,~)
        saveNote();
        writetable(T, reviewCsv);
        set(statusText, 'String', sprintf( ...
            'Saved: %s', reviewCsv));
        drawnow;
    end

    function keyPress(~, event)
        switch lower(event.Key)
            case {'rightarrow','e'}
                nextCall();
            case {'leftarrow','q'}
                previousCall();
            case 'a'
                setDecision("Accepted");
            case 'r'
                setDecision("Rejected");
            case 'p'
                playCall();
            case 's'
                saveReview();
        end
    end

    function closeReviewer(~,~)
        try
            saveReview();
        catch ME
            errordlg(['Review could not be saved: ' ME.message], 'Save failed');
            return;
        end
        delete(fig);
    end
end

function T = read_usv_table(path)
opts = detectImportOptions(path);
textColumns = {'SourceAudioFile','SourceAudioPath','Detector','SourceMatFile', ...
    'Start_mmss','CallID','OriginalSourceAudioFile','SourceSegments', ...
    'RecordingStartDateTime','CallDateTime','CallClockTime','ClockTimeBasis', ...
    'ReviewDecision','ReviewNotes','Type'};
textColumns = textColumns(ismember(textColumns,opts.VariableNames));
if ~isempty(textColumns), opts = setvartype(opts,textColumns,'string'); end
numericColumns = {'Start_s','LowFreq_kHz','HighFreq_kHz','Duration_ms','Score'};
numericColumns = numericColumns(ismember(numericColumns,opts.VariableNames));
if ~isempty(numericColumns), opts = setvartype(opts,numericColumns,'double'); end
T = readtable(path,opts);
end
