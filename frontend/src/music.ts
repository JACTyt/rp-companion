/**
 * Background music that follows the story's mood.
 * Each mood has a small generative arrangement played live with the Web Audio API, so no audio files ship with the app.
 * If the user put tracks into music/<mood>/, those play instead (shuffled loop).
 */
import type { Mood, MusicLibrary } from "./api";

type Wave = OscillatorType;

interface MoodSpec {
  bpm: number;
  root: number; // MIDI note of the key centre
  scale: number[]; // 7 intervals
  chords: number[]; // scale degrees, one chord per 2 bars
  pad: { wave: Wave; cutoff: number; gain: number; octave?: number };
  arp?: { steps: number[]; wave: Wave; gain: number; octave: number; decay: number; random?: boolean };
  bass?: { steps: number[]; wave: Wave; gain: number; len: number };
  kick?: number[];
  hat?: number[];
  snare?: number[];
  bells?: number; // chance per beat of a high random bell note
  reverb: number;
}

const MAJOR = [0, 2, 4, 5, 7, 9, 11];
const MINOR = [0, 2, 3, 5, 7, 8, 10];
const DORIAN = [0, 2, 3, 5, 7, 9, 10];
const PHRYGIAN = [0, 1, 3, 5, 7, 8, 10];

const SPECS: Record<Mood, MoodSpec> = {
  calm: {
    bpm: 66, root: 60, scale: MAJOR, chords: [0, 5, 3, 4],
    pad: { wave: "triangle", cutoff: 1100, gain: 0.05 },
    arp: { steps: [0, 6, 10], wave: "sine", gain: 0.05, octave: 12, decay: 1.6, random: true },
    bass: { steps: [0], wave: "sine", gain: 0.07, len: 3 }, reverb: 0.45,
  },
  romantic: {
    bpm: 72, root: 65, scale: MAJOR, chords: [3, 4, 2, 5],
    pad: { wave: "sine", cutoff: 1400, gain: 0.06 },
    arp: { steps: [0, 2, 4, 6, 8, 10, 12, 14], wave: "triangle", gain: 0.035, octave: 12, decay: 0.9 },
    bass: { steps: [0, 8], wave: "sine", gain: 0.07, len: 1.6 }, reverb: 0.5,
  },
  cheerful: {
    bpm: 108, root: 67, scale: MAJOR, chords: [0, 4, 5, 3],
    pad: { wave: "triangle", cutoff: 1800, gain: 0.035 },
    arp: { steps: [0, 2, 4, 6, 8, 10, 12, 14], wave: "square", gain: 0.022, octave: 12, decay: 0.25 },
    bass: { steps: [0, 4, 8, 12], wave: "triangle", gain: 0.08, len: 0.25 },
    kick: [0, 8], hat: [4, 12], reverb: 0.25,
  },
  tense: {
    bpm: 92, root: 57, scale: MINOR, chords: [0, 0, 5, 4],
    pad: { wave: "sawtooth", cutoff: 650, gain: 0.04 },
    arp: { steps: [0, 3, 6, 9, 12], wave: "triangle", gain: 0.025, octave: 0, decay: 0.3, random: true },
    bass: { steps: [0, 2, 4, 6, 8, 10, 12, 14], wave: "sawtooth", gain: 0.045, len: 0.15 },
    hat: [0, 2, 4, 6, 8, 10, 12, 14], bells: 0.08, reverb: 0.35,
  },
  action: {
    bpm: 132, root: 52, scale: MINOR, chords: [0, 5, 2, 6],
    pad: { wave: "sawtooth", cutoff: 1300, gain: 0.03 },
    arp: { steps: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15], wave: "square", gain: 0.018, octave: 12, decay: 0.12 },
    bass: { steps: [0, 2, 4, 6, 8, 10, 12, 14], wave: "sawtooth", gain: 0.06, len: 0.18 },
    kick: [0, 4, 8, 12], hat: [2, 6, 10, 14], snare: [4, 12], reverb: 0.2,
  },
  sad: {
    bpm: 60, root: 62, scale: MINOR, chords: [0, 5, 3, 4],
    pad: { wave: "sine", cutoff: 900, gain: 0.06 },
    arp: { steps: [0, 4, 8, 12], wave: "triangle", gain: 0.045, octave: 12, decay: 1.8 },
    bass: { steps: [0], wave: "sine", gain: 0.06, len: 3.5 }, reverb: 0.55,
  },
  mysterious: {
    bpm: 70, root: 61, scale: DORIAN, chords: [0, 1, 0, 6],
    pad: { wave: "triangle", cutoff: 800, gain: 0.05 },
    arp: { steps: [0, 7, 11], wave: "sine", gain: 0.04, octave: 24, decay: 2.2, random: true },
    bass: { steps: [0], wave: "sine", gain: 0.06, len: 3 }, bells: 0.12, reverb: 0.6,
  },
  eerie: {
    bpm: 50, root: 58, scale: PHRYGIAN, chords: [0, 1, 0, 4],
    pad: { wave: "sine", cutoff: 600, gain: 0.05, octave: -12 },
    bells: 0.22, reverb: 0.7,
  },
  epic: {
    bpm: 84, root: 50, scale: MINOR, chords: [0, 5, 2, 6],
    pad: { wave: "sawtooth", cutoff: 1500, gain: 0.04 },
    arp: { steps: [0, 4, 8, 12], wave: "sawtooth", gain: 0.025, octave: 12, decay: 0.7 },
    bass: { steps: [0, 6, 8], wave: "sawtooth", gain: 0.05, len: 0.6 },
    kick: [0, 6, 8], snare: [12], reverb: 0.45,
  },
};

const hz = (midi: number) => 440 * 2 ** ((midi - 69) / 12);
const noteAt = (s: MoodSpec, degree: number) => s.root + s.scale[((degree % 7) + 7) % 7] + 12 * Math.floor(degree / 7);
const chordNotes = (s: MoodSpec, degree: number) => [0, 2, 4].map((k) => noteAt(s, degree + k));

interface Voice {
  stop(fade: number): void;
}

/** One running arrangement for a mood. */
class GeneratedVoice implements Voice {
  private out: GainNode;
  private timer: number;
  private step = 0;
  private nextTime: number;

  constructor(private ctx: AudioContext, dry: AudioNode, wet: AudioNode, private noise: AudioBuffer, private s: MoodSpec, fade: number) {
    this.out = ctx.createGain();
    this.out.gain.setValueAtTime(0, ctx.currentTime);
    this.out.gain.linearRampToValueAtTime(1, ctx.currentTime + fade);
    const send = ctx.createGain();
    send.gain.value = s.reverb;
    this.out.connect(dry);
    this.out.connect(send).connect(wet);
    this.nextTime = ctx.currentTime + 0.1;
    this.timer = window.setInterval(() => this.schedule(), 100);
    this.schedule();
  }

  stop(fade: number) {
    const t = this.ctx.currentTime;
    this.out.gain.cancelScheduledValues(t);
    this.out.gain.setValueAtTime(this.out.gain.value, t);
    this.out.gain.linearRampToValueAtTime(0, t + fade);
    window.setTimeout(() => {
      clearInterval(this.timer);
      this.out.disconnect();
    }, fade * 1000 + 200);
  }

  private schedule() {
    const stepDur = 60 / this.s.bpm / 4;
    while (this.nextTime < this.ctx.currentTime + 0.4) {
      this.playStep(this.step, this.nextTime, stepDur);
      this.nextTime += stepDur;
      this.step++;
    }
  }

  private playStep(step: number, t: number, stepDur: number) {
    const s = this.s;
    const inBar = step % 16;
    const chordIdx = Math.floor(step / 32) % s.chords.length;
    const chord = chordNotes(s, s.chords[chordIdx]);
    if (step % 32 === 0) {
      const oct = s.pad.octave ?? 0;
      this.pad(t, stepDur * 32, chord.map((n) => n + oct), s.pad);
    }
    if (s.arp?.steps.includes(inBar)) {
      const pool = [...chord, chord[0] + 12];
      const n = s.arp.random ? pool[Math.floor(Math.random() * pool.length)] : pool[(step / 2) % pool.length | 0];
      this.pluck(t, n + s.arp.octave, s.arp.wave, s.arp.gain, s.arp.decay);
    }
    if (s.bass?.steps.includes(inBar)) this.pluck(t, chord[0] - 24, s.bass.wave, s.bass.gain, s.bass.len, 500);
    if (s.kick?.includes(inBar)) this.kick(t);
    if (s.hat?.includes(inBar)) this.hit(t, 7000, "highpass", 0.03, 0.05);
    if (s.snare?.includes(inBar)) this.hit(t, 1800, "bandpass", 0.08, 0.16);
    if (s.bells && inBar % 4 === 0 && Math.random() < s.bells) {
      const n = noteAt(s, Math.floor(Math.random() * 7)) + 24;
      this.pluck(t + Math.random() * stepDur * 2, n, "sine", 0.03, 3);
    }
  }

  private pad(t: number, dur: number, notes: number[], p: MoodSpec["pad"]) {
    const filter = this.ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.setValueAtTime(p.cutoff * 0.6, t);
    filter.frequency.linearRampToValueAtTime(p.cutoff, t + dur / 2);
    filter.frequency.linearRampToValueAtTime(p.cutoff * 0.6, t + dur);
    const g = this.ctx.createGain();
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(p.gain, t + Math.min(1.5, dur / 3));
    g.gain.setValueAtTime(p.gain, t + dur - 1);
    g.gain.linearRampToValueAtTime(0, t + dur + 1.5);
    filter.connect(g).connect(this.out);
    for (const n of notes) {
      for (const detune of [-7, 7]) {
        const o = this.ctx.createOscillator();
        o.type = p.wave;
        o.frequency.value = hz(n);
        o.detune.value = detune;
        o.connect(filter);
        o.start(t);
        o.stop(t + dur + 1.6);
      }
    }
  }

  private pluck(t: number, midi: number, wave: Wave, gain: number, decay: number, cutoff = 2400) {
    const o = this.ctx.createOscillator();
    o.type = wave;
    o.frequency.value = hz(midi);
    const f = this.ctx.createBiquadFilter();
    f.type = "lowpass";
    f.frequency.value = cutoff;
    const g = this.ctx.createGain();
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(gain, t + 0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, t + decay);
    o.connect(f).connect(g).connect(this.out);
    o.start(t);
    o.stop(t + decay + 0.05);
  }

  private kick(t: number) {
    const o = this.ctx.createOscillator();
    o.frequency.setValueAtTime(140, t);
    o.frequency.exponentialRampToValueAtTime(40, t + 0.25);
    const g = this.ctx.createGain();
    g.gain.setValueAtTime(0.18, t);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.4);
    o.connect(g).connect(this.out);
    o.start(t);
    o.stop(t + 0.45);
  }

  private hit(t: number, freq: number, type: BiquadFilterType, gain: number, decay: number) {
    const src = this.ctx.createBufferSource();
    src.buffer = this.noise;
    const f = this.ctx.createBiquadFilter();
    f.type = type;
    f.frequency.value = freq;
    const g = this.ctx.createGain();
    g.gain.setValueAtTime(gain, t);
    g.gain.exponentialRampToValueAtTime(0.0001, t + decay);
    src.connect(f).connect(g).connect(this.out);
    src.start(t);
    src.stop(t + decay + 0.05);
  }
}

/** The user's own files for a mood, shuffled and looped. */
class TrackVoice implements Voice {
  private audio = new Audio();
  private gain: GainNode;
  private order: string[];
  private i = 0;

  constructor(private ctx: AudioContext, dest: AudioNode, tracks: string[], fade: number) {
    this.order = [...tracks].sort(() => Math.random() - 0.5);
    this.gain = ctx.createGain();
    this.gain.gain.setValueAtTime(0, ctx.currentTime);
    this.gain.gain.linearRampToValueAtTime(1, ctx.currentTime + fade);
    ctx.createMediaElementSource(this.audio).connect(this.gain).connect(dest);
    this.audio.onended = () => this.play(this.i + 1);
    this.play(0);
  }

  private play(i: number) {
    this.i = i % this.order.length;
    this.audio.src = this.order[this.i];
    void this.audio.play().catch(() => {});
  }

  stop(fade: number) {
    const t = this.ctx.currentTime;
    this.gain.gain.cancelScheduledValues(t);
    this.gain.gain.setValueAtTime(this.gain.gain.value, t);
    this.gain.gain.linearRampToValueAtTime(0, t + fade);
    window.setTimeout(() => {
      this.audio.pause();
      this.audio.removeAttribute("src");
      this.gain.disconnect();
    }, fade * 1000 + 200);
  }
}

const FADE = 3;

export class MusicPlayer {
  private ctx: AudioContext | null = null;
  private master: GainNode | null = null;
  private wet: ConvolverNode | null = null;
  private noise: AudioBuffer | null = null;
  private voice: Voice | null = null;
  private mood: Mood | null = null;
  private library: MusicLibrary | null = null;
  private volume = 0.6;

  setLibrary(lib: MusicLibrary) {
    this.library = lib;
  }

  /** Must be called from a click: browsers only allow audio after a user gesture. */
  start(mood: Mood) {
    if (!this.ctx) this.setup();
    void this.ctx!.resume();
    this.mood = null;
    this.setMood(mood);
  }

  stop() {
    this.voice?.stop(1);
    this.voice = null;
    this.mood = null;
  }

  get playing() {
    return this.voice !== null;
  }

  setMood(mood: Mood) {
    if (!this.ctx || !this.master || mood === this.mood) return;
    this.mood = mood;
    this.voice?.stop(FADE);
    const tracks = this.library?.tracks[mood] ?? [];
    this.voice = tracks.length
      ? new TrackVoice(this.ctx, this.master, tracks, FADE)
      : new GeneratedVoice(this.ctx, this.master, this.wet!, this.noise!, SPECS[mood], FADE);
  }

  setVolume(v: number) {
    this.volume = v;
    if (this.ctx && this.master) this.master.gain.setTargetAtTime(v, this.ctx.currentTime, 0.1);
  }

  private setup() {
    const ctx = new AudioContext();
    this.ctx = ctx;
    this.master = ctx.createGain();
    this.master.gain.value = this.volume;
    const comp = ctx.createDynamicsCompressor();
    this.master.connect(comp).connect(ctx.destination);
    // Synthetic room: decaying stereo noise as the impulse response.
    const len = ctx.sampleRate * 3.5;
    const ir = ctx.createBuffer(2, len, ctx.sampleRate);
    for (let c = 0; c < 2; c++) {
      const d = ir.getChannelData(c);
      for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / len) ** 3;
    }
    this.wet = ctx.createConvolver();
    this.wet.buffer = ir;
    this.wet.connect(this.master);
    this.noise = ctx.createBuffer(1, ctx.sampleRate, ctx.sampleRate);
    const nd = this.noise.getChannelData(0);
    for (let i = 0; i < nd.length; i++) nd[i] = Math.random() * 2 - 1;
  }
}

/** One player for the whole app, so music keeps playing while moving between chats. */
export const music = new MusicPlayer();
