// 使用已有Playwright与Chromium的隔离context验证网站；不占用用户浏览器profile。
import { readFile, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { parseArgs } from "node:util";

const { values } = parseArgs({ options: {
  address: { type: "string" }, auth: { type: "string" }, playwright: { type: "string" },
  browser: { type: "string" }, submit: { type: "string", default: "" }, output: { type: "string" },
  complete: { type: "boolean", default: false },
} });
const required = ["address", "auth", "playwright", "browser", "output"];
if (required.some((key) => !values[key])) throw new Error("缺少验证参数");
const require = createRequire(import.meta.url);
const { chromium } = require(values.playwright);
const browser = await chromium.launch({ executablePath: values.browser, headless: true });
const errors = [];
const context = await browser.newContext({ storageState: JSON.parse(await readFile(values.auth, "utf8")) });
const page = await context.newPage();
page.on("pageerror", (error) => errors.push(error.message));
try {
  const { url } = JSON.parse(await readFile(values.address, "utf8"));
  await page.goto(url, { waitUntil: "networkidle" });
  await page.evaluate(() => sessionStorage.setItem("minimax.origin", "development"));
  await page.reload({ waitUntil: "networkidle" });
  await page.getByText("开发测试模式：本页提交和上传会归入开发测试。", { exact: false }).waitFor();
  await page.getByRole("button", { name: "音乐", exact: true }).click();
  await page.getByRole("button", { name: "打开模型对比", exact: true }).click();
  await page.getByRole("heading", { name: "同一要求，听听五种结果" }).waitFor();
  const capability = await (await page.request.get(`${url}/api/music/capabilities`)).json();
  const comparison = await (await page.request.get(`${url}/api/music/comparison`)).json();
  const submitted = [];
  for (const engine of values.submit.split(",").filter(Boolean)) {
    const model = capability.models.find((item) => item.id === engine);
    if (!model?.available) throw new Error(`模型未准备: ${engine}`);
    for (const seed of comparison.case.seeds) {
      if (comparison.jobs.some((job) => job.music_engine === engine && job.seed === seed && !["failed", "deleted"].includes(job.status))) continue;
      const response = page.waitForResponse((reply) => new URL(reply.url()).pathname === "/api/jobs" && reply.request().method() === "POST");
      await page.getByRole("button", { name: `生成 ${model.label} · seed ${seed}`, exact: true }).click();
      const reply = await response;
      const job = await reply.json();
      if (!reply.ok()) throw new Error(`网站提交失败: ${JSON.stringify(job)}`);
      if (job.music_engine !== engine || job.seed !== seed || job.comparison_case !== comparison.case.id) throw new Error("实际提交元数据与所选模型不符");
      submitted.push({ id: job.id, engine, seed, status: job.status });
      console.log(JSON.stringify(submitted.at(-1)));
    }
  }
  await page.reload({ waitUntil: "networkidle" });
  if (await page.getByRole("button", { name: "打开模型对比", exact: true }).isVisible()) await page.getByRole("button", { name: "打开模型对比", exact: true }).click();
  await page.getByRole("heading", { name: "同一要求，听听五种结果" }).waitFor();
  const audio = page.getByLabel("Suno公开参考", { exact: true });
  await audio.evaluate(async (element) => { await element.play(); });
  await page.waitForFunction(() => document.querySelector('audio[aria-label="Suno公开参考"]')?.currentTime > 0.2);
  const playback = await audio.evaluate((element) => ({ time: element.currentTime, error: element.error?.message ?? null, duration: element.duration }));
  const resultPlayback = [];
  if (values.complete) {
    const latest = await (await page.request.get(`${url}/api/music/comparison`)).json();
    if (latest.jobs.length !== 12 || latest.jobs.some((job) => job.status !== "completed" || !job.music_analysis)) throw new Error("十二条完成并分析的样本尚未全部就绪");
    for (const job of latest.jobs) {
      for (const prefix of ["原始样本", "音量匹配样本"]) {
        const player = page.getByLabel(`${prefix} ${job.id.slice(0, 6)}`, { exact: true });
        console.log(`检查播放: ${prefix} ${job.id.slice(0, 6)}`);
        await player.evaluate(async (element) => { await Promise.race([element.play(), new Promise((_, reject) => setTimeout(() => reject(new Error("播放启动超时")), 10000))]); });
        await page.waitForFunction((label) => document.querySelector(`audio[aria-label="${label}"]`)?.currentTime > 0.1, `${prefix} ${job.id.slice(0, 6)}`);
        resultPlayback.push(await player.evaluate((element) => ({ label: element.getAttribute("aria-label"), duration: element.duration, time: element.currentTime, error: element.error?.message ?? null })));
        await player.evaluate((element) => element.pause());
      }
    }
    const raw = latest.jobs[0].music_analysis.source_id;
    const download = await page.request.get(`${url}/api/files/${raw}?download=true`, { headers: { Range: "bytes=0-43" } });
    if (download.status() !== 206 || !(download.headers()["content-disposition"] ?? "").includes("attachment") || (await download.body()).length !== 44) throw new Error("原始音频范围下载或附件头验证失败");
    const images = page.locator(".music-comparison img");
    if (await images.count() !== 12) throw new Error("时频图数量不符");
    for (const summary of await page.getByText("查看音频诊断", { exact: true }).all()) await summary.click();
    for (const img of await images.all()) {
      await img.scrollIntoViewIfNeeded();
      await img.evaluate((element) => element.decode());
    }
  }
  await page.setViewportSize({ width: 390, height: 844 });
  const mobile = await page.evaluate(() => ({ viewport: innerWidth, content: document.documentElement.scrollWidth }));
  await page.screenshot({ path: `${values.output}.png`, fullPage: true });
  if (mobile.content > mobile.viewport) throw new Error(`手机横向溢出: ${JSON.stringify(mobile)}`);
  if (errors.length) throw new Error(`浏览器异常: ${errors.join("; ")}`);
  const result = { submitted, playback, result_playback: resultPlayback, mobile, browser_errors: errors, source: comparison.case.source_page, version: comparison.case.suno_version };
  await writeFile(`${values.output}.json`, JSON.stringify(result, null, 2));
  console.log(JSON.stringify({ verified: true, submitted: submitted.length, playback, mobile }));
} finally { await context.close(); await browser.close(); }
