import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { expect, it } from "vitest";

it("对比验收脚本在读取生成能力前启用并刷新开发模式", () => {
  const folder = mkdtempSync(`${tmpdir()}/music-origin-`);
  const stub = resolve(folder, "playwright.cjs");
  writeFileSync(
    stub,
    `const vm=require('node:vm');
const store={};let reloaded=false;
const page={on(){},async goto(){},async reload(){reloaded=store['minimax.origin']==='development'},
 async evaluate(fn){return vm.runInNewContext('('+fn.toString()+')()', {sessionStorage:{setItem(k,v){store[k]=v}}})},
 getByRole(){return {async click(){},async waitFor(){}}},getByText(){return {async waitFor(){if(!reloaded)throw Error('mode not refreshed')}}},
 request:{async get(){if(store['minimax.origin']!=='development'||!reloaded)throw Error('missing development');throw Error('origin-ready')}}};
module.exports={chromium:{async launch(){return {async newContext(){return {async newPage(){return page},async close(){}}},async close(){}}}}};`,
  );
  writeFileSync(resolve(folder, "auth.json"), "{}");
  writeFileSync(resolve(folder, "address.json"), '{"url":"http://localhost"}');
  const args = [
    "--address",
    resolve(folder, "address.json"),
    "--auth",
    resolve(folder, "auth.json"),
    "--playwright",
    stub,
    "--browser",
    "fixture",
    "--output",
    resolve(folder, "result"),
    "--submit",
    "heartmula3",
  ];
  const script = resolve("../scripts/verify_music_comparison.mjs");
  try {
    const normal = spawnSync(process.execPath, [script, ...args], { encoding: "utf8" });
    expect(normal.stderr).toContain("origin-ready");
    const content = readFileSync(script, "utf8");
    const mutant = resolve(folder, "mutant.mjs");
    writeFileSync(
      mutant,
      content.replace(
        'sessionStorage.setItem("minimax.origin", "development")',
        'sessionStorage.setItem("minimax.origin", "user")',
      ),
    );
    const mutation = spawnSync(process.execPath, [mutant, ...args], { encoding: "utf8" });
    expect(mutation.stderr).not.toContain("origin-ready");
    expect(mutation.stderr).toMatch(/mode not refreshed|missing development/);
  } finally {
    rmSync(folder, { recursive: true });
  }
});
