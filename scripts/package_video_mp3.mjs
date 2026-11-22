#!/usr/bin/env node
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const android = path.join(root, "android/video-mp3");
execFileSync("bash", [path.join(android, "build.sh")], { cwd: android, stdio: "inherit" });
execFileSync(process.execPath, ["tests/verify-audio.mjs", "build/qa"], { cwd: android, stdio: "inherit" });
const destination = path.join(root, "frontend/public/tools/video-mp3");
fs.mkdirSync(destination, { recursive: true });
for (const filename of ["video-mp3.apk", "video-mp3-source.zip"]) {
  fs.copyFileSync(path.join(android, "build", filename), path.join(destination, filename));
}
const apk = fs.readFileSync(path.join(destination, "video-mp3.apk"));
const metadata = { version: "1.0.0", bytes: apk.length, sha256: createHash("sha256").update(apk).digest("hex") };
fs.writeFileSync(path.join(root, "frontend/src/videoMp3Release.json"), `${JSON.stringify(metadata, null, 2)}\n`);
console.log(`Website APK ready: ${metadata.bytes} bytes, SHA-256 ${metadata.sha256}`);
