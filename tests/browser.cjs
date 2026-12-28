const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.env.KG_PLAYWRIGHT || "playwright");

async function check() {
  const base = process.env.KG_BROWSER_BASE || "http://127.0.0.1:51943";
  const evidence = process.env.KG_SCREENSHOT_DIR || path.join(process.cwd(), ".evidence", "screenshots");
  fs.mkdirSync(evidence, { recursive: true });
  const screenshot = async (page, name) => {
    const monochrome = process.env.KG_MONOCHROME === "1";
    if (monochrome) await page.evaluate(() => document.documentElement.classList.add("report-monochrome"));
    try {
      await page.screenshot({ path: path.join(evidence, name), fullPage: true });
    } finally {
      if (monochrome) await page.evaluate(() => document.documentElement.classList.remove("report-monochrome"));
    }
  };
  const browser = await chromium.launch({ executablePath: process.env.KG_BROWSER_EXECUTABLE });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    const problems = [];
    page.on("pageerror", (error) => problems.push(error.message));
    page.on("console", (entry) => {
      if (entry.type() === "error") problems.push(entry.location().url + " " + entry.text());
    });
    await page.goto(base + "/");
    await page.getByRole("heading", { name: "资料库" }).waitFor();
    await screenshot(page, "01-library.png");

    await page.getByRole("link", { name: "打开图谱" }).click();
    await page.getByRole("heading", { name: "操作系统 · 虚拟内存" }).waitFor();
    await page.getByRole("searchbox", { name: "搜索知识点" }).fill("TLB");
    const node = page.locator("#node-list").getByRole("button", { name: "TLB", exact: true });
    await node.click();
    await page.locator("#node-detail").getByRole("heading", { name: "TLB", exact: true }).waitFor();
    assert.match(await page.locator("#node-detail").innerText(), /第 2 页/);
    await page.getByRole("checkbox", { name: "仅突出邻居" }).check();
    await page.getByRole("button", { name: "放大", exact: true }).click();
    await page.getByRole("button", { name: "重置视图" }).click();
    const bookUrl = page.url();
    await screenshot(page, "02-graph.png");

    await page.getByRole("link", { name: "登录后加入复习清单" }).waitFor();
    await page.goto(base + "/review");
    await page.waitForURL("**/login");
    await page.getByLabel("用户名").fill("missing_demo_user");
    await page.locator('input[name="password"]').fill("invalid-demo-password");
    await page.getByRole("button", { name: "登录", exact: true }).click();
    await page.getByText("用户名或密码有误。", { exact: true }).waitFor();
    await page.setViewportSize({ width: 800, height: 570 });
    await screenshot(page, "06-login-rejected.png");
    await page.setViewportSize({ width: 1440, height: 960 });

    await page.getByRole("main").getByRole("link", { name: "注册", exact: true }).click();
    const readerName = "browser_" + Date.now().toString(36);
    await page.getByLabel("用户名").fill(readerName);
    await page.locator('input[name="password"]').fill("browser-demo-password");
    await page.getByLabel("确认密码").fill("browser-demo-password");
    await page.getByRole("button", { name: "创建账号" }).click();
    await page.getByRole("link", { name: "我的复习" }).waitFor();
    assert.equal(await page.getByRole("link", { name: "内容管理" }).count(), 0);
    assert.equal((await page.request.get(base + "/admin")).status(), 403);
    await page.getByRole("button", { name: "退出", exact: true }).click();
    await page.goto(base + "/review");
    await page.waitForURL("**/login");
    await page.getByLabel("用户名").fill(readerName);
    await page.locator('input[name="password"]').fill("browser-demo-password");
    await page.getByRole("button", { name: "登录", exact: true }).click();
    await page.getByRole("link", { name: "我的复习" }).waitFor();
    await page.goto(bookUrl);
    await page.getByRole("button", { name: "加入复习清单" }).click();
    await page.getByRole("button", { name: "掌握", exact: true }).click();
    await page.getByText("下次复习", { exact: false }).waitFor();
    await page.getByRole("link", { name: "我的复习" }).click();
    await page.getByRole("heading", { name: "TLB", exact: true }).waitFor();
    await screenshot(page, "03-review.png");

    if (process.env.KG_BROWSER_ADMIN && process.env.KG_BROWSER_PASSWORD) {
      await page.getByRole("button", { name: "退出", exact: true }).click();
      await page.getByRole("link", { name: "登录", exact: true }).click();
      await page.getByLabel("用户名").fill(process.env.KG_BROWSER_ADMIN);
      await page.getByLabel("密码").fill(process.env.KG_BROWSER_PASSWORD);
      await page.getByRole("button", { name: "登录", exact: true }).click();
      await page.getByRole("link", { name: "内容管理" }).click();
      await page.getByRole("link", { name: /操作系统 · 虚拟内存/ }).click();
      await page.getByLabel("解释", { exact: true }).waitFor();
      const field = page.getByLabel("解释", { exact: true });
      const original = await field.inputValue();
      await field.fill(original + " 浏览器校订流程验证。");
      await page.getByRole("button", { name: "保存草稿" }).click();
      await page.getByText("草稿已保存。", { exact: true }).waitFor();
      await page.getByLabel("解释", { exact: true }).fill(original);
      await page.getByRole("button", { name: "保存草稿" }).click();
      await page.getByText("草稿已保存。", { exact: true }).waitFor();
      assert.match(await page.locator("#source-text").innerText(), /虚拟内存/);
      await screenshot(page, "04-editor.png");
    }

    const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true });
    await mobile.goto(bookUrl);
    await mobile.locator("#node-detail").getByRole("heading", { name: "TLB", exact: true }).waitFor();
    const widths = await mobile.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth]);
    assert.ok(widths[0] <= widths[1], "移动端出现横向溢出");
    await screenshot(mobile, "05-mobile.png");
    assert.deepEqual(problems, []);
    console.log("PASS: guest graph and login redirect, denied login, registration, reader restriction, logout and relogin, graph search, review, mobile layout" +
      (process.env.KG_BROWSER_ADMIN ? ", administrator editing" : ""));
  } finally {
    await browser.close();
  }
}

check().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
