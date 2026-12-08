# Meter

Meter blends a lower and a higher pitched copy of your voice. The desktop app uses the same streaming effect for microphone input, file preview, and WAV export. The original `dual_gender.py` command remains available for Praat-based file processing.

## Run

Create a virtual environment with `python -m venv .venv`. Activate it with `source .venv/bin/activate` on macOS or `.venv\Scripts\Activate.ps1` in Windows PowerShell. Run `python -m pip install -r requirements.txt`, then `python gui.py`. The Python installation needs Tkinter (`python -m tkinter` opens its test window).

## Use as a microphone

- **macOS** — Install [BlackHole 2ch](https://github.com/ExistentialAudio/BlackHole) and restart Meter and the calling app. In Meter, select your physical microphone and send to **BlackHole 2ch**. Grant microphone access when macOS prompts. In the calling app, select **BlackHole 2ch** as the mic.
- **Windows** — Install [VB-CABLE](https://vb-audio.com/Cable/) and follow its reboot instructions. Send Meter to **CABLE Input** and choose **CABLE Output** as the mic in the calling app. When endpoints appear more than once, choose devices under the same Windows audio host, such as WASAPI.

Choose headphones as the live output to hear the effect locally. If your headset includes a mic, you can select it for both input and output. For a call, choose the virtual cable as the live output. Live audio uses the output device’s default sample rate.

Click **Record** to capture the processed microphone in memory. You can record directly or during a live session. **Stop recording** ends capture and live output, then opens the WAV save dialog. Recording directly uses only the microphone. Long takes use about 11 MiB of RAM per minute at 48 kHz.

## Process a recording

Choose a file on the File tab, adjust the voice controls, and use Preview or Export WAV. Stop live audio before using File mode. Each voice layer has a volume slider for its contribution and a degree slider for its pitch shift, from zero to one octave lower or higher. Metallicity adds ring modulation. Live and Preview respond as you move the sliders. Export uses the settings selected at the start. The scrolling green line shows the processed output volume, with louder sections higher on the display. WAV and FLAC are supported, with additional formats depending on libsndfile. macOS also tries `afconvert` for unsupported input formats.
