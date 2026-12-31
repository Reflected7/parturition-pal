# Parturition Pal

Parturition Pal records mouse ultrasonic vocalizations with a Raspberry Pi 5 and a USB ultrasonic microphone. The touchscreen app writes 384 kHz, 16-bit mono WAV files in nominal five-minute segments. It organizes recordings by date and microphone on the attached USB drive.

## Source files and downloads

- Raspberry Pi recorder — the source and SD-image recipe are in this repository. Use **Code → Download ZIP** to obtain a local copy, then follow the recorder instructions below.
- macOS analysis — [download the installer and scripts](https://raw.githubusercontent.com/Reflected7/parturition-pal/main/downloads/Parturition_Pal_Mac_Analysis.zip) and follow the [analysis README](analysis/README.md).
- Original microphone holder — [STL files, print settings, and license](hardware/README.md).

The study characterized passive ultrasonic recording and candidate review in five mouse deliveries. Independently timed deliveries are needed to validate the precision of acoustic birth timing.

## Hardware

| Component | Reference setup |
|---|---|
| Raspberry Pi | Raspberry Pi 5, 8 GB RAM, official Active Cooler |
| Touchscreen | Hosyond 5-inch 800 × 480 MIPI DSI display, ASIN B0CXTFN8K9, with a Pi 5-compatible DSI cable |
| Screen enclosure | [Thingiverse make 1241903](https://www.thingiverse.com/make:1241903) |
| Microphone | Dodotronic Ultramic 384K PRO (UM384PRO), USB |
| Microphone holder | [Bodies](hardware/Ultramic384KPRO_2Bodies.stl) and [caps](hardware/Ultramic384KPRO_2Caps.stl) |
| Clock backup | Pi 5 onboard RTC with the [official ML2020 backup battery](https://www.raspberrypi.com/products/rtc-battery/) at J5 BAT |
| Storage | 32 GB or larger microSD for the operating system and a separate USB drive formatted as exFAT and labeled `USV_FLASH` |

## Flash the recorder

If you build an SD image from this repository, the output is a compressed `.img.xz` and its SHA-256 checksum. GitHub Actions stages the candidate files for maintainer testing. Other users can build an image locally or install on a clean Raspberry Pi OS Desktop system.

1. Download the image and its checksum. In the download directory run `shasum -a 256 -c Parturition-Pal-Raspberry-Pi-5-arm64.img.xz.sha256` on macOS, or `sha256sum -c Parturition-Pal-Raspberry-Pi-5-arm64.img.xz.sha256` on Linux.
2. Open [Raspberry Pi Imager](https://www.raspberrypi.com/software/). Choose **Raspberry Pi 5**, select **Use custom**, and open the compressed image.
3. Select the microSD card and write the image. Imager erases the selected card. If asked, skip OS customization to keep the preset login and leave network settings blank.
4. Boot the Pi with the touchscreen attached. Parturition Pal is configured to open automatically. If prompted to sign in on an image from this build, use username `admin` and password `admin`.
5. Connect a microphone and the prepared USB drive. Make a short test recording, press **Stop**, and check that the WAV file plays or has a readable header before running a study. Use **Eject** to unmount the recording volume.

The candidate uses the desktop storage service for eject. Prepare the recording drive on another computer before first use. In-app formatting depends on a separate device-specific administrator helper that is not installed with this candidate. The recorder attempts to disable Wi-Fi while capture is running.

## Local login and network setup

- **Local account** is `admin` with the initial password `admin`. To change it, leave the kiosk with **Ctrl+Alt+D**, open Terminal on the Pi, and run `passwd`. Change the initial password before connecting the Pi to a network.
- **Ethernet** uses automatic addressing on a typical DHCP network. Plug the Pi into your router or network switch and let it obtain an address.
- **Wi-Fi** is set up on the Pi. Leave the kiosk with **Ctrl+Alt+D**. Set your WLAN country under **Preferences → Control Centre → Localisation → Set WLAN Country**. Then use the desktop network icon to select your Wi-Fi network and enter its password. Open **Parturition Pal** from the Applications menu to return to the kiosk. The recorder attempts to disable Wi-Fi during capture. Set up or troubleshoot Wi-Fi before starting a recording.

The image ships without saved network profiles or authorized SSH keys. SSH is off by default. For Raspberry Pi desktop network settings, see [Raspberry Pi configuration](https://www.raspberrypi.com/documentation/computers/configuration.html).

## Build the image

The builder starts from a checksummed [Raspberry Pi OS Desktop Trixie ARM64 image](https://www.raspberrypi.com/software/operating-systems/). It installs the recorder and its dependencies without copying a deployed SD card. Raspberry Pi OS creates the local `admin` account on first boot and signs it into the desktop automatically. The builder removes saved network profiles, old network provisioning files, and SSH keys from the staged image before compression.

In GitHub, run **Actions → Build Parturition Pal SD image → Run workflow**. When the job succeeds, open **Releases** and download the image and checksum from the new draft release. The workflow also runs when its own configuration changes on `main`. For a local build, use an ARM64 Linux host with loop and mount access, at least 12 GB of available build storage, and `curl`, `e2fsprogs`, `openssl`, `parted`, `util-linux`, and `xz-utils`.

```bash
sudo bash image/build-image.sh
```

The builder writes the image and checksum to `dist/`. Check automatic kiosk launch from a freshly flashed card, touchscreen, microphone detection, 384 kHz mono WAV output, Stop, and Eject on a spare microSD card before attaching the image to a release.

## Install on an existing clean Raspberry Pi OS Desktop setup

On a Pi 5 running 64-bit Raspberry Pi OS Trixie with Desktop, unpack this source tree and run `sudo bash install.sh` from the tree. The package installer requires internet access. Sign out and back in to start the kiosk. Press **Ctrl+Alt+D** from the kiosk launcher to return to the desktop.

## Mac analysis

Use the [macOS analysis README](analysis/README.md) to install the source package. The default destination is `~/Documents/DeepSqueak`. MATLAB and its required toolboxes are installed separately.

## Licensing

The original Parturition Pal recorder, build, and macOS analysis software are available under the [MIT License](LICENSE). The lab’s original microphone holder STLs are available under [CERN-OHL-S-2.0](LICENSES/CERN-OHL-S-2.0.txt). See the [holder README](hardware/README.md) for the file scope.

DeepSqueak and its Mouse YOLO R3 network are retrieved from their upstream repository under its included BSD 3-Clause license. MATLAB and its toolboxes have their own license. The linked Thingiverse enclosure carries the license and attribution at its source.
