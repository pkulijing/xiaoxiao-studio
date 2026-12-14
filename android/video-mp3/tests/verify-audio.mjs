import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import path from "node:path";
const directory = process.argv[2] || "build/qa";
for (const channels of [1, 2]) {
  for (const rate of [16000, 44100, 48000]) {
    const filename = path.join(directory, `tone-${channels}-${rate}.mp3`);
    const probe = JSON.parse(execFileSync("ffprobe", ["-v", "error", "-show_streams", "-of", "json", filename], { encoding: "utf8" }));
    const stream = probe.streams[0];
    assert.equal(stream.codec_name, "mp3");
    assert.equal(stream.channels, channels);
    assert.equal(Number(stream.sample_rate), rate);
    assert.ok(Math.abs(Number(stream.duration) - 2) < 0.12, "duration/speed mismatch");
    const data = execFileSync("ffmpeg", ["-v", "error", "-i", filename, "-f", "f32le", "-acodec", "pcm_f32le", "-"], { maxBuffer: 10000000 });
    const samples = new DataView(data.buffer, data.byteOffset, data.byteLength);
    for (let ch = 0; ch < channels; ch++) {
      const frequency = ch === 0 ? 440 : 880;
      let power = 0, real = 0, imaginary = 0;
      // Ignore MP3 encoder delay at both ends.
      const n = rate;
      for (let i = 0; i < n; i++) {
        const value = samples.getFloat32(((Math.floor(rate / 2) + i) * channels + ch) * 4, true);
        power += value * value;
        real += value * Math.cos(2 * Math.PI * frequency * i / rate);
        imaginary += value * Math.sin(2 * Math.PI * frequency * i / rate);
      }
      const rms = Math.sqrt(power / n);
      const expected = (ch === 0 ? 12000 : 6000) / 32768 / Math.sqrt(2);
      assert.ok(Math.abs(rms / expected - 0.95) < 0.08, `amplitude mismatch ${rms}`);
      const tonePower = 2 * (real * real + imaginary * imaginary) / n;
      assert.ok(tonePower / power > 0.95, "tone frequency or stereo channel mismatch");
    }
  }
}
console.log("Independent MP3 decode: duration, amplitude, frequency and stereo passed (6 fixtures)");

for (const extension of ["wav", "mp3"]) {
  const filename = path.join(directory, `merged.${extension}`);
  const probe = JSON.parse(execFileSync("ffprobe", ["-v", "error", "-show_streams", "-of", "json", filename], {encoding:"utf8"}));
  assert.equal(probe.streams[0].sample_rate,"44100");
  assert.equal(probe.streams[0].channels,2);
  assert.ok(Math.abs(Number(probe.streams[0].duration)-2)<0.12);
  const data = execFileSync("ffmpeg",["-v","error","-i",filename,"-f","f32le","-acodec","pcm_f32le","-"],{maxBuffer:10000000});
  const pcm=new DataView(data.buffer,data.byteOffset,data.byteLength);
  // Centered windows avoid MP3 encoder delay and the join itself.
  for(const [start,frequency] of [[0.2,440],[1.2,880]]) {
    for(let channel=0;channel<2;channel++) {
      let power=0,real=0,imaginary=0;
      const count=22050;
      for(let i=0;i<count;i++) {
        const value=pcm.getFloat32(((Math.floor(start*44100)+i)*2+channel)*4,true);
        power+=value*value; real+=value*Math.cos(2*Math.PI*frequency*i/44100); imaginary+=value*Math.sin(2*Math.PI*frequency*i/44100);
      }
      assert.ok(2*(real*real+imaginary*imaginary)/count/power>0.95,"merged sequence, resampling frequency or mono duplication mismatch");
      assert.ok(Math.sqrt(power/count)>0.18,"merged audio too quiet");
    }
  }
}
console.log("Independent merge decode: WAV/MP3 duration, sequence, resampling and mono duplication passed");
