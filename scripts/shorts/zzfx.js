// Short sound effects made in code, with ZzFX 1.4.0 by Frank Force (https://github.com/KilledByAPixel/ZzFX).
// buildSamples is copied from it unchanged; the playing part needs a browser, so it is left out. Our effects and mixer are below.
//   node zzfx.js OUT.wav        every effect once, three seconds apart, to choose from by ear
/*
  ZzFX MIT License
  
  Copyright (c) 2019 - Frank Force
  
  Permission is hereby granted, free of charge, to any person obtaining a copy
  of this software and associated documentation files (the "Software"), to deal
  in the Software without restriction, including without limitation the rights
  to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
  copies of the Software, and to permit persons to whom the Software is
  furnished to do so, subject to the following conditions:
  
  The above copyright notice and this permission notice shall be included in all
  copies or substantial portions of the Software.
  
  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
  IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
  FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
  AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
  LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
  OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
  SOFTWARE.
*/
const fs = require('node:fs');

const ZZFX = {
    sampleRate: 44100,

    // build an array of samples
    buildSamples: function
    (
        volume = 1, 
        randomness = .05,
        frequency = 220,
        attack = 0,
        sustain = 0,
        release = .1,
        shape = 0,
        shapeCurve = 1,
        slide = 0, 
        deltaSlide = 0, 
        pitchJump = 0, 
        pitchJumpTime = 0, 
        repeatTime = 0, 
        noise = 0,
        modulation = 0,
        bitCrush = 0,
        delay = 0,
        sustainVolume = 1,
        decay = 0,
        tremolo = 0,
        filter = 0
    )
    {
        // init parameters
        let sampleRate = this.sampleRate,
            PI2 = Math.PI*2, 
            abs = Math.abs, 
            sign = v => v<0?-1:1, 
            startSlide = slide *= 500 * PI2 / sampleRate / sampleRate,
            startFrequency = frequency *= 
                (1 + randomness*2*Math.random() - randomness) * PI2 / sampleRate,
            modOffset = 0, // modulation offset  
            repeat = 0,    // repeat offset
            crush = 0,     // bit crush offset
            jump = 1,      // pitch jump timer
            length,        // sample length
            b,             // sample buffer
            t = 0,         // sample time
            i = 0,         // sample index 
            s = 0,         // sample value
        f,             // wave frequency

        // biquad LP/HP filter
        quality = 2, w = PI2 * abs(filter) * 2 / sampleRate,
        cos = Math.cos(w), alpha = Math.sin(w) / 2 / quality,
        a0 = 1 + alpha, a1 = -2*cos / a0, a2 = (1 - alpha) / a0,
        b0 = (1 + sign(filter) * cos) / 2 / a0, 
        b1 = -(sign(filter) + cos) / a0, b2 = b0,
        x2 = 0, x1 = 0, y2 = 0, y1 = 0;

        // scale by sample rate
        const minAttack = 9; // prevent pop if attack is 0
        attack = attack * sampleRate || minAttack;
        decay *= sampleRate;
        sustain *= sampleRate;
        release *= sampleRate;
        delay *= sampleRate;
        deltaSlide *= 500 * PI2 / sampleRate**3;
        modulation *= PI2 / sampleRate;
        pitchJump *= PI2 / sampleRate;
        pitchJumpTime *= sampleRate;
        repeatTime = repeatTime * sampleRate | 0;

        // allocate the full sample buffer up front, much faster than growing an array
        length = attack + decay + sustain + release + delay | 0;
        b = new Float32Array(length > 0 ? length : 0);

        // generate waveform
        for(; i < length; b[i++] = s * volume)                 // sample
        {
            if (!(++crush%(bitCrush*100|0)))                   // bit crush
            {
                s = shape? shape>1? shape>2? shape>3? shape>4? // wave shape
                    (t/PI2%1 < shapeCurve/2? 1 : -1) :         // 5 square duty
                    Math.sin(t**3) :                           // 4 noise
                    Math.max(Math.min(Math.tan(t),1),-1):      // 3 tan
                    1-(2*t/PI2%2+2)%2:                         // 2 saw
                    1-4*abs(Math.round(t/PI2)-t/PI2):          // 1 triangle
                    Math.sin(t);                               // 0 sin

                s = (repeatTime ?
                        1 - tremolo + tremolo*Math.sin(PI2*i/repeatTime) // tremolo
                        : 1) *
                    (shape>4?s:sign(s)*abs(s)**shapeCurve) * // shape curve
                    (i < attack ? i/attack :                 // attack
                    i < attack + decay ?                     // decay
                    1-((i-attack)/decay)*(1-sustainVolume) : // decay falloff
                    i < attack  + decay + sustain ?          // sustain
                    sustainVolume :                          // sustain volume
                    i < length - delay ?                     // release
                    (length - i - delay)/release *           // release falloff
                    sustainVolume :                          // release volume
                    0);                                      // post release

                s = delay ? s/2 + (delay > i ? 0 :           // delay
                    (i<length-delay? 1 : (length-i)/delay) * // release delay 
                    b[i-delay|0]/2/volume) : s;              // sample delay

                if (filter)                                  // apply filter
                    s = y1 = b2*x2 + b1*(x2=x1) + b0*(x1=s) - a2*y2 - a1*(y2=y1);
            }

            f = (frequency += slide += deltaSlide) *// frequency
                Math.cos(modulation*modOffset++);   // modulation
            t += f + f*noise*(i*i*PI2%2-1);         // noise

            if (jump && ++jump > pitchJumpTime)     // pitch jump
            { 
                frequency += pitchJump;             // apply pitch jump
                startFrequency += pitchJump;        // also apply to start
                jump = 0;                           // stop pitch jump time
            } 

            if (repeatTime && !(++repeat % repeatTime)) // repeat
            { 
                frequency = startFrequency;   // reset frequency
                slide = startSlide;           // reset slide
                jump ||= 1;                   // reset pitch jump time
            }
        }

        return b; // return sample buffer
    },
};

// volume, randomness, frequency, attack, sustain, release, shape (0 sine, 1 triangle, 4 noise), curve, slide, deltaSlide, pitchJump, jumpTime, repeat, noise, modulation, crush, delay, sustainVolume, decay, tremolo, filter (below 0 keeps the lows)
// Randomness is always 0, so a Short sounds the same each time it is made.
const FX = {
  start: ['Switch on', [0.6, 0, 330, 0.01, 0.05, 0.35, 0, 1, 0, 0, 330, 0.08, 0, 0, 0, 0, 0.14, 0.7, 0.05]],
  tick: ['One plane counted', [0.5, 0, 880, 0, 0.004, 0.045, 0, 1.3]],
  ping: ['Radar ping', [0.6, 0, 1174.7, 0.003, 0.03, 0.55, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0.22, 0.55, 0.06]],
  sweep: ['Camera sweep', [1.3, 0, 400, 0.2, 0.02, 0.42, 4, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, -260]],
  rise: ['The dive', [0.45, 0, 70, 1.9, 0.5, 0.06, 1, 1, 0.1, 0.12]],
  hit: ['The answer', [1.3, 0, 96, 0.002, 0.08, 1.1, 0, 0.8, -0.09, 0, 0, 0, 0, 0, 0, 0, 0, 0.8, 0.12]],
  ask: ['Your turn', [0.55, 0, 587.3, 0.005, 0.06, 0.45, 0, 1, 0, 0, 293.7, 0.11, 0, 0, 0, 0, 0.16, 0.7, 0.05]],
};

// cues: [[effect, seconds, gain, semitones up]]. Repeats of the same note are only made once.
function effects(file, cues, seconds) {
  const mix = new Float64Array(Math.round(seconds * ZZFX.sampleRate)), made = {};
  for (const [name, at, gain = 1, up = 0] of cues) {
    const key = `${name} ${up}`, note = FX[name][1].slice(); note[2] *= 2 ** (up / 12);
    const s = made[key] ||= ZZFX.buildSamples(...note), from = Math.round(at * ZZFX.sampleRate);
    for (let i = Math.max(0, -from); i < s.length && from + i < mix.length; i += 1) mix[from + i] += s[i] * gain;
  }
  const pcm = Buffer.alloc(44 + mix.length * 2);
  pcm.write('RIFF', 0); pcm.writeUInt32LE(36 + mix.length * 2, 4); pcm.write('WAVEfmt ', 8); pcm.writeUInt32LE(16, 16); pcm.writeUInt16LE(1, 20); pcm.writeUInt16LE(1, 22);
  pcm.writeUInt32LE(ZZFX.sampleRate, 24); pcm.writeUInt32LE(ZZFX.sampleRate * 2, 28); pcm.writeUInt16LE(2, 32); pcm.writeUInt16LE(16, 34); pcm.write('data', 36); pcm.writeUInt32LE(mix.length * 2, 40);
  mix.forEach((v, i) => pcm.writeInt16LE(Math.round(Math.max(-1, Math.min(1, v)) * 32000), 44 + i * 2));
  fs.writeFileSync(file, pcm);
}

module.exports = { ZZFX, FX, effects };
if (require.main === module) effects(process.argv[2], Object.keys(FX).map((name, i) => [name, 0.2 + 3 * i]), 3 * Object.keys(FX).length);
