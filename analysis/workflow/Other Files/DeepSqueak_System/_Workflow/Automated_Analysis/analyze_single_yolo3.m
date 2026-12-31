clear; clc; close all force;
deepSqueakRoot = getenv('DEEPSQUEAK_ROOT');
inputWav = getenv('DEEPSQUEAK_INPUT_WAV');
outputFolder = getenv('DEEPSQUEAK_OUTPUT_DIR');
networkPath = getenv('DEEPSQUEAK_NETWORK');
if isempty(deepSqueakRoot), error('DEEPSQUEAK_ROOT was not supplied.'); end
if isempty(inputWav), error('DEEPSQUEAK_INPUT_WAV was not supplied.'); end
if isempty(outputFolder), error('DEEPSQUEAK_OUTPUT_DIR was not supplied.'); end
if isempty(networkPath), error('DEEPSQUEAK_NETWORK was not supplied.'); end
if ~isfolder(deepSqueakRoot), error('DeepSqueak root not found: %s', deepSqueakRoot); end
if ~isfile(inputWav), error('Input WAV not found: %s', inputWav); end
if ~isfile(networkPath), error('Mouse YOLO R3 network not found: %s', networkPath); end
if ~isfolder(outputFolder), mkdir(outputFolder); end
cd(deepSqueakRoot);
addpath(deepSqueakRoot);
addpath(genpath(fullfile(deepSqueakRoot, 'Functions')));
if exist('SqueakDetect', 'file') ~= 2, error('SqueakDetect.m could not be found.'); end
Settings = [0;110;30;0.05];
likelyLow_kHz = 30; likelyHigh_kHz = 110; likelyMinDur_ms = 20; likelyMaxDur_ms = 200; likelyMinScore = 0.05;
[~, wavBase, wavExt] = fileparts(inputWav); wavName = [wavBase wavExt];
[~, networkBase, ~] = fileparts(networkPath); safeNetworkBase = regexprep(networkBase, '[^\w]', '_');
outBase = sprintf('%s__%s', wavBase, safeNetworkBase);
outMat = fullfile(outputFolder, [outBase '.mat']);
outCsv = fullfile(outputFolder, [outBase '_calls.csv']);
masterCsv = fullfile(outputFolder, 'batch_call_locations_master.csv');
masterXlsx = fullfile(outputFolder, 'batch_call_locations_master.xlsx');
fprintf('\nSINGLE-RECORDING YOLO3 ANALYSIS\nInput WAV: %s\nNetwork: %s\nOutput: %s\n\n', inputWav, networkPath, outputFolder);
networkStruct = load(networkPath);
Calls = SqueakDetect(inputWav, networkStruct, wavName, Settings, 1, 1, networkBase);
audiodata = audioinfo(inputWav);
detection_metadata = struct('wavPath',inputWav,'wavName',wavName,'networkPath',networkPath,'networkBase',networkBase,'Settings',Settings,'runDateTime',char(datetime('now')));
if isempty(Calls)
    EmptyCalls = table();
    save(outMat, 'EmptyCalls', 'audiodata', 'detection_metadata');
    T = table(strings(0,1), strings(0,1), zeros(0,1), strings(0,1), ...
        zeros(0,1), zeros(0,1), zeros(0,1), zeros(0,1), ...
        'VariableNames', {'SourceAudioFile','Detector','Start_s','Start_mmss', ...
        'LowFreq_kHz','HighFreq_kHz','Duration_ms','Score'});
    writetable(T, outCsv); writetable(T, masterCsv);
    enrich_exports(masterCsv, masterXlsx);

    fprintf('Analysis completed successfully with zero calls.\n');
    return;
end
save(outMat, 'Calls', 'audiodata', 'detection_metadata');
T = Calls; box = T.Box;
T.SourceAudioFile = repmat(string(wavName), height(T), 1);
T.SourceAudioPath = repmat(string(inputWav), height(T), 1);
T.Detector = repmat(string(networkBase), height(T), 1);
T.SourceMatFile = repmat(string(outMat), height(T), 1);
T.Start_s = box(:,1); T.Start_min = T.Start_s ./ 60; T.Start_mmss = seconds_to_mmss(T.Start_s);
T.LowFreq_kHz = box(:,2); T.Duration_s = box(:,3); T.Duration_ms = T.Duration_s .* 1000;
T.Bandwidth_kHz = box(:,4); T.HighFreq_kHz = T.LowFreq_kHz + T.Bandwidth_kHz;
T.CenterTime_s = T.Start_s + T.Duration_s ./ 2; T.CenterFreq_kHz = T.LowFreq_kHz + T.Bandwidth_kHz ./ 2;
T.FilteredFlag = T.LowFreq_kHz >= likelyLow_kHz & T.HighFreq_kHz <= likelyHigh_kHz & T.Duration_ms >= likelyMinDur_ms & T.Duration_ms <= likelyMaxDur_ms & T.Score >= likelyMinScore;
preferredColumns = {'SourceAudioFile';'Detector';'Start_s';'Start_mmss';'LowFreq_kHz';'HighFreq_kHz';'Duration_ms';'Score';'Type';'Accept';'FilteredFlag';'SourceMatFile';'SourceAudioPath';'CenterTime_s';'CenterFreq_kHz';'Bandwidth_kHz'};
existingPreferred = preferredColumns(ismember(preferredColumns, T.Properties.VariableNames));
remainingColumns = setdiff(T.Properties.VariableNames, existingPreferred, 'stable');
T = T(:, [existingPreferred; remainingColumns(:)]); T = sortrows(T, 'Start_s');
writetable(T, outCsv); writetable(T, masterCsv);
enrich_exports(masterCsv, masterXlsx);
fprintf('ANALYSIS COMPLETE. Calls: %d\n', height(T));
function mmss = seconds_to_mmss(t)
    mmss = strings(numel(t), 1);
    for ii = 1:numel(t)
        minutes = floor(t(ii) / 60); secondsPart = t(ii) - minutes * 60;
        mmss(ii) = string(sprintf('%02d:%05.2f', minutes, secondsPart));
    end
end

function enrich_exports(masterCsv, masterXlsx)
    python = getenv('DEEPSQUEAK_PYTHON');
    helper = getenv('DEEPSQUEAK_HELPER');
    folder = getenv('DEEPSQUEAK_ANALYSIS_FOLDER');
    command = sprintf('%s %s enrich %s', shell_quote(python), shell_quote(helper), shell_quote(folder));
    [status, output] = system(command);
    fprintf('%s', output);
    if status ~= 0, error('Adding source/clock metadata failed: %s', output); end
    opts = detectImportOptions(masterCsv);
    names = {'CallID','OriginalSourceAudioFile','SourceSegments','Start_mmss', ...
        'RecordingStartDateTime','CallDateTime','CallClockTime','ClockTimeBasis'};
    opts = setvartype(opts,names,'string');
    T = readtable(masterCsv,opts);
    try, writetable(T, masterXlsx); catch ME, warning('XLSX export failed: %s', ME.message); end
end
function out = shell_quote(value)
    % POSIX single-quote escaping, including apostrophes in filenames.
    q = char(39);
    out = [q strrep(value, q, [q char(34) q char(34) q]) q];
end
