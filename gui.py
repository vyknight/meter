"""Launch Meter with python gui.py."""
from collections import deque
import os
from pathlib import Path
import queue
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
import sounddevice as sd
import soundfile as sf

from audio_engine import BLOCK, LiveSession, VoiceBlend, VoiceSettings
from dual_gender import load_audio


class Meter:
    def __init__(self, root):
        self.root = root
        root.title('Meter')
        panel = ttk.Frame(root, padding=16)
        panel.pack(fill='both', expand=True)
        self.settings = VoiceSettings()
        self.controls = {}
        self.layer_sliders = []
        controls = ttk.Frame(panel)
        controls.pack(fill='x')
        controls.columnconfigure(1, weight=1)
        for row, (field, label) in enumerate((('lower', 'Male volume'),
                                              ('lower_degree', 'Male degree'),
                                              ('higher', 'Female volume'),
                                              ('higher_degree', 'Female degree'),
                                              ('metallicity', 'Metallicity'))):
            value = tk.DoubleVar(value=getattr(self.settings, field) * 100)
            self.controls[field] = value
            ttk.Label(controls, text=label).grid(row=row, column=0, sticky='w')
            scale = ttk.Scale(controls, variable=value, from_=0, to=100)
            if field != 'metallicity':
                self.layer_sliders.append(scale)
            scale.grid(row=row, column=1, sticky='ew', padx=8)
            readout = ttk.Label(controls, width=5, text=f'{value.get():.0f}%')
            readout.grid(row=row, column=2)
            value.trace_add('write', lambda *_, v=value, r=readout: self.update_settings(v, r))
        self.voice_layers = tk.BooleanVar(value=True)
        ttk.Checkbutton(panel, text="Male/female voice layers", variable=self.voice_layers,
                        command=self.refresh_settings).pack(anchor="w")
        self.auto_steps = tk.BooleanVar()
        ttk.Checkbutton(panel, text="Automatic pitch steps", variable=self.auto_steps,
                        command=self.refresh_settings).pack(anchor="w")
        ttk.Label(panel, text='Output volume').pack(anchor='w', pady=(6, 0))
        self.levels = deque([0.0] * 160, maxlen=160)
        self.scope = tk.Canvas(panel, height=54, background='#102018', highlightthickness=0)
        self.scope.pack(fill='x')
        self.trace = self.scope.create_line(0, 52, 1, 52, fill='#57e48c', width=2)
        self.scope.bind('<Configure>', lambda _: self.draw_volume())
        tabs = ttk.Notebook(panel)
        tabs.pack(fill='both', expand=True, pady=12)
        live = ttk.Frame(tabs, padding=12)
        file = ttk.Frame(tabs, padding=12)
        tabs.add(live, text='Live')
        tabs.add(file, text='File')
        devices = sd.query_devices()
        hosts = sd.query_hostapis()
        self.devices = {f"{d['name']} ({hosts[d['hostapi']]['name']}, {i})": i for i, d in enumerate(devices)}
        inputs = [k for k, i in self.devices.items() if devices[i]['max_input_channels']]
        outputs = [k for k, i in self.devices.items() if devices[i]['max_output_channels']]

        def choose(parent, label, options, default):
            ttk.Label(parent, text=label).pack(anchor='w')
            box = ttk.Combobox(parent, values=options, state='readonly', width=52)
            box.set(default)
            box.pack(fill='x', pady=(0, 8))
            return box

        defaults = sd.default.device
        default_input = next((name for name in inputs if self.devices[name] == defaults[0]), '')
        default_output = next((name for name in outputs if self.devices[name] == defaults[1]), '')
        cable = next((name for name in outputs if any(s in name.lower() for s in ('blackhole', 'cable input'))), '')
        self.mic = choose(live, 'Microphone', inputs, default_input)
        self.output = choose(live, 'Live output', outputs, cable or default_output)
        self.start = ttk.Button(live, text='Start live', command=self.toggle_live)
        self.start.pack(fill='x')
        self.record = ttk.Button(live, text='Record', command=self.toggle_record)
        self.record.pack(fill='x')
        self.path = tk.StringVar()
        ttk.Button(file, text='Choose audio…', command=self.pick).pack(fill='x')
        ttk.Label(file, textvariable=self.path, wraplength=380).pack()
        self.preview_device = choose(file, 'Preview output', outputs, default_output)
        self.preview = ttk.Button(file, text='Preview', command=lambda: self.file_action(False))
        self.preview.pack(fill='x')
        self.export = ttk.Button(file, text='Export WAV…', command=lambda: self.file_action(True))
        self.export.pack(fill='x')
        self.status = tk.StringVar(value='Ready')
        ttk.Label(panel, textvariable=self.status, wraplength=400).pack(anchor='w')
        self.session = self.worker = None
        self.recording = self.closing = False
        self.cancel = threading.Event()
        self.notices = queue.SimpleQueue()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(75, self.poll)

    def update_settings(self, value, readout):
        readout.configure(text=f'{value.get():.0f}%')
        self.refresh_settings()

    def refresh_settings(self):
        for slider in self.layer_sliders:
            slider.state(["!disabled" if self.voice_layers.get() else "disabled"])
        self.settings = VoiceSettings(voice_layers=self.voice_layers.get(), auto_steps=self.auto_steps.get(), **{key: var.get() / 100 for key, var in self.controls.items()})
        if self.session:
            self.session.settings = self.settings

    def report_level(self, samples):
        rms = np.sqrt(np.mean(samples ** 2))
        db = 20 * np.log10(max(float(rms), 0.001))
        self.levels.append(float(np.clip((db + 60) / 60, 0, 1)))

    def draw_volume(self):
        levels = tuple(self.levels)
        width, height = self.scope.winfo_width(), self.scope.winfo_height()
        points = []
        for i, level in enumerate(levels):
            points.extend((i * width / (len(levels) - 1), height - 2 - level * (height - 4)))
        self.scope.coords(self.trace, *points)

    def launch(self, target):
        self.levels.extend([0.0] * self.levels.maxlen)
        self.worker = threading.Thread(target=target, daemon=True)
        self.worker.start()

    def toggle_live(self):
        if self.session:
            self.session.stop.set()
            return
        self.start_capture(live=True)

    def start_capture(self, live):
        if self.worker:
            return
        if not self.mic.get() or (live and not self.output.get()):
            self.status.set('Select a microphone' + (' and live output.' if live else '.'))
            return
        output = self.devices[self.output.get()] if live else None
        self.session = LiveSession(self.devices[self.mic.get()], output, self.settings,
                                   self.notices, self.report_level)
        for box in (self.mic, self.output):
            box.configure(state='disabled')
        if live:
            self.start.configure(text='Stop live')
            self.status.set('Live')
        else:
            self.start.configure(state='disabled')
            self.begin_take()
        self.preview.configure(state='disabled')
        self.export.configure(state='disabled')
        self.launch(self.session.run)

    def begin_take(self):
        self.session.start_recording()
        self.recording = True
        self.record.configure(text='Stop recording')
        self.status.set('Recording…')

    def toggle_record(self):
        if not self.session:
            self.start_capture(live=False)
        elif not self.recording:
            self.begin_take()
        else:
            self.session.stop.set()
            self.start.configure(state='disabled')
            self.record.configure(state='disabled')
            self.status.set('Stopping…')

    def finish_take(self):
        rate, blocks = self.session.finish_recording()
        self.recording = False
        self.record.configure(text='Record')
        self.status.set('Ready')
        if not blocks:
            return
        while True:
            path = filedialog.asksaveasfilename(title='Save recording', initialfile='recording.wav',
                                               defaultextension='.wav', filetypes=[('WAV', '*.wav')])
            if not path:
                if messagebox.askyesno('Discard recording?', 'Discard this unsaved recording?'):
                    return
                continue
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=Path(path).parent, suffix='.wav', delete=False) as tmp:
                    temporary = tmp.name
                with sf.SoundFile(temporary, 'w', rate, 1, subtype='FLOAT') as sink:
                    for block in blocks:
                        sink.write(block)
                os.replace(temporary, path)
                self.status.set(f'Saved {path}')
                return
            except (OSError, sf.SoundFileError) as exc:
                messagebox.showerror('Could not save recording', str(exc))
            finally:
                if temporary:
                    Path(temporary).unlink(missing_ok=True)

    def pick(self):
        path = filedialog.askopenfilename()
        if path:
            self.path.set(path)

    def file_action(self, export):
        if self.worker:
            self.cancel.set()
            return
        path = self.path.get()
        if not path:
            self.pick()
            path = self.path.get()
        if not path:
            return
        target = None
        if export:
            target = filedialog.asksaveasfilename(initialfile=Path(path).stem + '-meter.wav', defaultextension='.wav', filetypes=[('WAV', '*.wav')])
            if not target:
                return
        device = self.devices.get(self.preview_device.get())
        export_settings = self.settings
        self.record.configure(state='disabled')
        self.cancel.clear()
        self.start.configure(state='disabled')
        self.export.configure(state='disabled')
        self.preview.configure(text='Cancel')
        self.status.set('Exporting…' if export else 'Previewing…')

        def render():
            temporary = None
            try:
                samples, rate = load_audio(path)
                processor = VoiceBlend(rate)
                if target:
                    with tempfile.NamedTemporaryFile(dir=Path(target).parent, suffix='.wav', delete=False) as tmp:
                        temporary = tmp.name
                    sink = sf.SoundFile(temporary, 'w', rate, 1)
                else:
                    sink = sd.OutputStream(device=device, samplerate=rate, channels=1, dtype='float32')
                with sink:
                    for offset in range(0, len(samples), BLOCK):
                        if self.cancel.is_set():
                            return
                        mono = samples[offset:offset + BLOCK].mean(axis=1, dtype=np.float32)
                        changed = processor.process(mono, export_settings if target else self.settings)
                        sink.write(changed)
                        self.report_level(changed)
                if target:
                    os.replace(temporary, target)
                    temporary = None
                    self.notices.put(f'Saved {target}')
            except (Exception, SystemExit) as exc:
                self.notices.put(f'File audio failed — {exc}')
            finally:
                if temporary:
                    Path(temporary).unlink(missing_ok=True)
        self.launch(render)

    def poll(self):
        if self.worker:
            self.draw_volume()
        if self.worker and not self.worker.is_alive():
            if self.recording:
                self.finish_take()
            self.worker = self.session = None
            self.recording = False
            self.start.configure(text='Start live', state='normal')
            self.preview.configure(text='Preview', state='normal')
            self.export.configure(state='normal')
            self.record.configure(text='Record', state='normal')
            for box in (self.mic, self.output):
                box.configure(state='readonly')
            if 'failed' not in self.status.get() and not self.status.get().startswith('Saved '):
                self.status.set('Ready')
        while not self.notices.empty():
            notice = self.notices.get()
            self.status.set(notice)
        if self.closing and not self.worker:
            self.root.destroy()
        else:
            self.root.after(75, self.poll)

    def close(self):
        self.closing = True
        self.cancel.set()
        if self.session:
            self.session.stop.set()


if __name__ == '__main__':
    root = tk.Tk()
    Meter(root)
    root.mainloop()
