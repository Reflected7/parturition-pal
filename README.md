# Parturition Pal

Parturition Pal records mouse ultrasonic vocalizations with a Raspberry Pi 5 and a USB ultrasonic microphone. The touchscreen app writes 384 kHz, 16-bit mono WAV files in nominal five-minute segments. It organizes recordings by date and microphone on the attached USB drive.

This repository contains the recorder source, the microphone holder design files, and the recipe for building a flashable Raspberry Pi OS image. The companion macOS workflow for DeepSqueak is under development.

## Hardware

| Component | Reference setup |
|---|---|
| Raspberry Pi | Raspberry Pi 5, 8 GB RAM, official Active Cooler |
| Touchscreen | Hosyond 5-inch 800 × 480 MIPI DSI display, ASIN B0CXTFN8K9, with a Pi 5-compatible DSI cable |
| Screen enclosure | [Thingiverse make 1241903](https://www.thingiverse.com/make:1241903) |
| Microphone | Dodotronic Ultramic 384K PRO (UM384PRO), USB |
| Microphone holder | [Bodies](hardware/Ultramic384KPRO_2Bodies.stl) and [caps](hardware/Ultramic384KPRO_2Caps.stl) |
| Storage | microSD for the operating system and a separate USB drive formatted as exFAT and labeled `USV_FLASH` |

## Flash the recorder

A boot-tested release will provide a compressed `.img.xz` SD image and its SHA-256 checksum. A successful Actions build attaches both files to a draft release for testing.

1. Download the image and its checksum. In the download directory run `shasum -a 256 -c Parturition-Pal-Raspberry-Pi-5-arm64.img.xz.sha256` on macOS, or `sha256sum -c Parturition-Pal-Raspberry-Pi-5-arm64.img.xz.sha256` on Linux.
2. Open [Raspberry Pi Imager](https://www.raspberrypi.com/software/). Choose **Raspberry Pi 5**, select **Use custom**, and open the compressed image.
3. Select the microSD card and write the image. Imager erases the selected card.
4. Boot the Pi with the touchscreen attached and complete the Raspberry Pi OS user setup if prompted. The kiosk opens after desktop sign-in. Parturition Pal also appears in the desktop applications menu.
5. Connect a microphone and the prepared USB drive. Make a short test recording, press **Stop**, and check that the WAV file plays or has a readable header before running a study. Use **Eject** to unmount the recording volume.

The candidate uses the desktop storage service for eject. Prepare the recording drive on another computer before first use. In-app formatting depends on a separate device-specific administrator helper that is not installed with this candidate. The recorder attempts to disable Wi-Fi while capture is running.

## Build the image

The builder starts from a checksummed [Raspberry Pi OS Desktop Trixie ARM64 image](https://www.raspberrypi.com/software/operating-systems/). It installs the recorder and its dependencies without copying a deployed SD card. The base image still handles user setup. The build adds no site-specific account, Wi-Fi credentials, recordings, or SSH keys.

In GitHub, run **Actions → Build Parturition Pal SD image → Run workflow**. When the job succeeds, open **Releases** and download the image and checksum from the new draft release. The workflow also runs when its own configuration changes on `main`. For a local build, use an ARM64 Linux host with loop and mount access, at least 12 GB of available build storage, and `curl`, `e2fsprogs`, `parted`, `util-linux`, and `xz-utils`.

```bash
sudo bash image/build-image.sh
```

The builder writes the image and checksum to `dist/`. Check the first boot, touchscreen, microphone detection, 384 kHz mono WAV output, Stop, and Eject on a spare microSD card before attaching the image to a release.

## Install on an existing clean Raspberry Pi OS Desktop setup

On a Pi 5 running 64-bit Raspberry Pi OS Trixie with Desktop, unpack this source tree and run `sudo bash install.sh` from the tree. The package installer requires internet access. Sign out and back in to start the kiosk. Press **Ctrl+Alt+D** from the kiosk launcher to return to the desktop.

## Mac analysis

The planned companion installer will place the analysis workflow under `~/Documents/DeepSqueak`. MATLAB and its required toolboxes are installed separately.

## Licensing

The release candidate is for review. Confirm the recorder and printed-part licenses and include the relevant third-party notices before publication.
