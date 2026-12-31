# Parturition Pal Mac audio analysis

This package runs the downstream Parturition Pal analysis on an Apple silicon Mac. The Raspberry Pi recorder is documented in the [Parturition Pal repository](https://github.com/Reflected7/parturition-pal). This ZIP is the companion analysis supplement.

## Reference environment

The recording unit ran 64-bit Raspberry Pi OS based on Debian 13.5 (Trixie), with kernel 6.18.34+rpt-rpi-2712 and Python 3.13.5. The analysis workstation was an Apple silicon Mac (Mac14,6, arm64) running macOS Sequoia 15.7.3 (24G419), MATLAB R2026a (26.1.0.3251617), Python 3.12.11, and FFmpeg 8.1.1. The MATLAB installation included Deep Learning Toolbox, Computer Vision Toolbox, Signal Processing Toolbox, Image Processing Toolbox, and Parallel Computing Toolbox. Matplotlib supports the optional call-activity report and Prism tables.

DeepSqueak is retrieved from [DrCoffey/DeepSqueak](https://github.com/DrCoffey/DeepSqueak/tree/465db149556eda6e57851a712696dadefabcf30f) at commit `465db149556eda6e57851a712696dadefabcf30f`. The installer verifies the SHA-256 checksum of `2025.02.18.Mouse.YoloR3.mat` against the model used by the analysis workstation.

## Install locally

1. Install a licensed copy of MATLAB R2026a and the toolboxes listed above. The default MATLAB path is `/Applications/MATLAB_R2026a.app/bin/matlab`. To select another location, export `PARTURITION_MATLAB` with the full path to its executable and run the launchers from that Terminal session.
2. Install the Xcode Command Line Tools for Git, and install Python 3 and FFmpeg. For example, with Homebrew installed, run `brew install python ffmpeg`. To enable the optional activity outputs, install Matplotlib in an activated Python environment using `python3 -m pip install matplotlib`. Run the launchers from that same Terminal session when using a Python environment.
3. Extract this ZIP and double-click `Install.command`. An internet connection is needed to fetch the pinned DeepSqueak version. The install destination is `~/Documents/DeepSqueak`. If that folder already exists, install to a separate destination from Terminal in the extracted folder:

   ```bash
   bash Install.command "$HOME/Documents/Parturition_Pal_Analysis"
   ```

4. Open the installed folder. The numbered launchers are at its root, with their supporting MATLAB, Bash, and Python scripts under `Other Files/DeepSqueak_System/_Workflow`. Keep these paths intact.

## Analyze one recording

1. Copy the WAV segments for one session and one microphone from `USV_FLASH/USV_recordings` into `1 - PUT_RAW_AUDIO_FILES_HERE`. Use the original names and keep separate microphone streams in separate runs. Start with an empty input folder and retain a copy of the raw files.
2. Run **2 - CLICK_ME_TO_BEGIN_ANALYSIS.command**. The runner validates consecutive segment numbers and 384 kHz, signed 16-bit mono PCM, then joins the segments to RF64 WAV without re-encoding. It preserves segment provenance and runs the Mouse YOLO R3 detector in MATLAB. On success it moves the input copies into the run's `Raw_Audio_Files` folder under `Completed_Analyses`.
3. Run **3 - REVIEW_CANDIDATE_CALLS.command**, choose the run folder, and use the MATLAB review window to accept or reject each candidate. The saved review table lets you resume a partially reviewed run.
4. Run **4 - CONSOLIDATED_CALL_FINDINGS.command** and select the same folder. It stages the reviewed files, writes the accepted-call tables and MATLAB spectrogram images, and verifies the export. The optional activity stage creates Word and Prism files when Matplotlib is available and at least 10 calls were accepted.
5. **5 - CLEAN_UP_FILES.command** is optional. It proposes permanent removal of the concatenated recording and audio unrelated to accepted calls after Step 4 has been verified. Keep your original archive and review the file list before confirming.

The release launchers use paths relative to the installed folder. The audited detector, review, and export algorithms are included as MATLAB and Python source. MATLAB, its toolboxes, and FFmpeg are separate installations. DeepSqueak is supplied by its upstream repository under its included BSD 3-Clause license.

## License

The original Parturition Pal installer and analysis scripts in this package are licensed under the [MIT License](LICENSE). DeepSqueak and its pretrained network are retrieved from the pinned upstream repository, where they are distributed under the included BSD 3-Clause license. MATLAB and its toolboxes are separately licensed.
