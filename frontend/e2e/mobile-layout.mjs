import assert from "node:assert/strict";
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium, webkit } from "playwright-core";

// Run against a production build. Every API/media request is fulfilled locally;
// this suite never authenticates, submits a paid search or calls an ad provider.
const base = process.env.LAYOUT_BASE_URL ?? "http://127.0.0.1:3100";
const output = process.env.LAYOUT_OUTPUT_DIR ?? "/tmp/opencode/mobile-layout";
const widths = [375, 390, 430, 768, 1440, 1600, 1920];
await mkdir(output, { recursive: true });

const metric = { value: null, status: "INSUFFICIENT_DATA", reason_codes: [], unit: "people" };
const analytics = {
  estimated_metrics: { estimated_total_spend: metric, estimated_reach: metric },
  burst_index: metric,
  duplicate_statistics: metric,
};
const media = [
  [{ type: "image", url: "https://media.layout.test/loaded.svg" }],
  [{ type: "image", url: "https://media.layout.test/broken.jpg" }],
  [],
  [{ type: "video", url: "https://media.layout.test/video.mp4", thumbnail_url: "https://media.layout.test/broken.jpg" }],
  [{ type: "image", url: "javascript:invalid" }, { type: "image", url: "https://media.layout.test/loaded.svg" }],
  [{ type: "video", url: "https://media.layout.test/video.mp4" }],
];
const items = media.map((assets, index) => ({
  library_id: `100000000000000${index}`,
  platform: "meta",
  page_name: `Dữ liệu kiểm thử UI ${index + 1}`,
  title: `Quảng cáo kiểm thử ${index + 1}`,
  body: "Kiểm tra bố cục và trạng thái media bằng dữ liệu cố định, không gọi nguồn quảng cáo.",
  status: "active",
  publisher_platforms: ["facebook", "instagram", "whatsapp", "messenger", "threads", "audience_network"],
  messaging_destinations: [],
  creative_media_types: assets.map((asset) => asset.type),
  media: assets,
  analytics,
}));
const results = { items, returned_count: items.length, has_more: false, next_cursor: null, seed: "layout-test" };
const report = [];

async function measure(page) {
  return page.evaluate(() => {
    const aside = document.querySelector("aside");
    const overlay = document.querySelector("[data-mobile-overlay]");
    const grid = document.querySelector('[aria-label="Kết quả quảng cáo"]');
    const style = getComputedStyle(aside);
    const card = grid?.firstElementChild;
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    const painter = canvas.getContext("2d");
    if (overlay) {
      painter.fillStyle = getComputedStyle(overlay).backgroundColor;
      painter.fillRect(0, 0, 1, 1);
    }
    return {
      viewport: innerWidth,
      visualViewport: window.visualViewport.width,
      scrollWidth: document.documentElement.scrollWidth,
      bodyWidth: document.body.scrollWidth,
      background: style.backgroundColor,
      sidebarZ: Number(style.zIndex),
      overlayZ: overlay ? Number(getComputedStyle(overlay).zIndex) : null,
      overlayBackground: overlay ? getComputedStyle(overlay).backgroundColor : null,
      overlayPixel: overlay ? Array.from(painter.getImageData(0, 0, 1, 1).data) : null,
      bodyPosition: document.body.style.position,
      rootOverflow: getComputedStyle(document.documentElement).overflow,
      font: getComputedStyle(document.body).fontFamily,
      columns: grid ? getComputedStyle(grid).gridTemplateColumns.split(" ").length : null,
      cardBackground: card ? getComputedStyle(card).backgroundColor : null,
      cardBorder: card ? getComputedStyle(card).borderColor : null,
      cardBorderWidth: card ? getComputedStyle(card).borderTopWidth : null,
      sidebarOnTop: document.elementFromPoint(100, 200)?.closest("aside") !== null,
      viewportMeta: document.querySelector('meta[name="viewport"]').content,
      unresolved: Array.from(document.querySelectorAll("[class]"))
        .flatMap((element) => [...element.className.toString().matchAll(/var\((--[\w-]+)/g)]
          .filter((match) => !getComputedStyle(element).getPropertyValue(match[1]).trim())
          .map((match) => match[1])),
    };
  });
}

function assertLayout(measurement, width) {
  assert.equal(measurement.viewport, width);
  assert.ok(Math.abs(measurement.visualViewport - width) < 1);
  assert.ok(measurement.scrollWidth <= width, `Horizontal overflow: ${JSON.stringify(measurement)}`);
  assert.ok(measurement.bodyWidth <= width);
  assert.equal(measurement.background, "rgb(255, 255, 255)");
  assert.equal(measurement.cardBackground, "rgb(255, 255, 255)");
  assert.equal(measurement.cardBorder, "rgb(228, 228, 231)");
  assert.equal(measurement.cardBorderWidth, "1px");
  assert.equal(measurement.columns, width < 768 ? 1 : width < 1200 ? 2 : width < 1600 ? 3 : width < 1920 ? 4 : 5);
  assert.equal(measurement.unresolved.length, 0, `Unresolved tokens: ${measurement.unresolved}`);
  assert.ok(measurement.viewportMeta.includes("width=device-width"));
}

for (const engine of [chromium, webkit]) {
  const browser = await engine.launch({ headless: true });
  try {
    for (const width of widths) {
      const context = await browser.newContext({
        viewport: { width, height: 900 },
        isMobile: width < 1024,
        hasTouch: width < 1024,
      });
      const page = await context.newPage();
      const errors = [];
      page.on("pageerror", (error) => errors.push(error.message));
      let releaseImages;
      const imageGate = new Promise((resolve) => { releaseImages = resolve; });
      let releaseVideo;
      const videoGate = new Promise((resolve) => { releaseVideo = resolve; });
      await context.route("**/api/v1/**", async (route) => {
        const url = new URL(route.request().url());
        const responses = {
          "/api/v1/users/me": { user: { full_name: "Kiểm thử UI", email: "layout@example.test" }, tenant: { name: "Workspace kiểm thử" } },
          "/api/v1/subscriptions/me": { plan: { display_name: "FREE", can_use_advanced_filters: true } },
          "/api/v1/subscriptions/usage": { operations: [] },
          "/api/v1/auth/csrf": { csrf_token: "offline-layout-test" },
          "/api/v1/discovery/feed": results,
          "/api/v1/search/ads": results,
          "/api/v1/history": {},
        };
        assert.ok(url.pathname in responses, `Unexpected API request: ${url.pathname}`);
        await route.fulfill({ json: responses[url.pathname] });
      });
      await context.route("https://media.layout.test/**", async (route) => {
        if (route.request().url().endsWith("video.mp4")) await videoGate;
        if (!route.request().url().endsWith("loaded.svg")) {
          await route.fulfill({ status: 404, body: "Missing test media" });
          return;
        }
        await imageGate;
        await route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#dbeafe"/><text x="320" y="180" text-anchor="middle" fill="#1e40af" font-size="28">Media test fixture</text></svg>' });
      });

      await page.goto(base, { waitUntil: "domcontentloaded" });
      const grid = page.getByRole("list", { name: "Kết quả quảng cáo" });
      await grid.waitFor();
      await page.getByRole("status", { name: "Đang tải media" }).first().waitFor();
      releaseImages();
      const cards = grid.locator(":scope > div");
      await cards.first().scrollIntoViewIfNeeded();
      await page.waitForFunction(() => document.querySelector('[aria-label="Kết quả quảng cáo"] img')?.naturalWidth > 0);
      await cards.nth(1).scrollIntoViewIfNeeded();
      await cards.nth(1).getByText("URL CDN đã hết hạn hoặc trình duyệt không tải được trực tiếp").waitFor();
      await cards.nth(2).getByText("Nguồn không cung cấp media").waitFor();
      assert.equal(await cards.nth(2).locator("img, video").count(), 0);
      await cards.nth(3).scrollIntoViewIfNeeded();
      await cards.nth(3).getByText("Không tải được ảnh xem trước").waitFor();
      await cards.nth(3).getByRole("button", { name: "Phát video" }).click();
      await cards.nth(3).locator("video").waitFor({ state: "attached" });
      assert.equal(await cards.nth(3).locator("video").count(), 1, "Broken thumbnail must not prevent video playback");
      releaseVideo();
      await cards.nth(3).getByText("URL CDN đã hết hạn hoặc trình duyệt không tải được trực tiếp").waitFor();
      await cards.nth(4).scrollIntoViewIfNeeded();
      await page.waitForFunction(() => document.querySelectorAll('[aria-label="Kết quả quảng cáo"] > div')[4].querySelector("img")?.naturalWidth > 0);
      await page.evaluate(() => window.scrollTo(0, 0));

      const input = page.getByPlaceholder(/Nhập từ khóa sản phẩm/);
      await input.fill("Truy vấn kiểm thử");
      await page.getByRole("button", { name: "Tìm kiếm", exact: true }).click();
      await page.getByText(/Đang hiển thị kết quả Tìm kiếm quảng cáo/).waitFor();
      assert.equal(await page.getByRole("button", { name: "Làm mới quảng cáo", exact: true }).count(), 1);
      const closed = await measure(page);
      assertLayout(closed, width);
      assert.equal(closed.rootOverflow, "visible", "Do not conceal layout overflow with a global crop");
      await page.screenshot({ path: path.join(output, `${engine.name()}-${width}-search.png`), fullPage: true });

      await page.getByRole("button", { name: "Bộ lọc nâng cao", exact: true }).click();

      const modes = page.getByRole("group", { name: "Phương thức tìm kiếm" });
      for (const name of ["Hình ảnh", "Video / URL", "Từ khóa"]) {
        await modes.getByRole("button", { name, exact: true }).click();
        assertLayout(await measure(page), width);
      }
      await page.getByLabel("Quốc gia (ISO2)").waitFor();
      assertLayout(await measure(page), width);
      await page.screenshot({ path: path.join(output, `${engine.name()}-${width}-filters.png`), fullPage: false });
      await page.getByRole("button", { name: "Bộ lọc nâng cao", exact: true }).click();

      let opened = null;
      if (width < 1024) {
        const trigger = page.getByRole("button", { name: "Mở menu", exact: true });
        await page.evaluate(() => window.scrollTo(0, 0));
        await trigger.click();
        const close = page.getByRole("button", { name: "Đóng menu", exact: true });
        await close.waitFor();
        // Wait for the actual drawer geometry, including its CSS transition.
        await page.waitForFunction(() => Math.abs(document.querySelector("aside").getBoundingClientRect().left) < 1);
        opened = await measure(page);
        assertLayout(opened, width);
        assert.ok(opened.sidebarZ > opened.overlayZ);
        assert.ok(opened.sidebarOnTop);
        assert.equal(opened.bodyPosition, "fixed");
        assert.equal(opened.rootOverflow, "hidden");
        assert.deepEqual(opened.overlayPixel.slice(0, 3), [0, 0, 0]);
        assert.ok(Math.abs(opened.overlayPixel[3] - 76.5) <= 1);
        await page.screenshot({ path: path.join(output, `${engine.name()}-${width}-menu-open.png`) });
        const lockedY = await page.evaluate(() => scrollY);
        if (engine === webkit) {
          // Playwright mobile WebKit does not implement mouse.wheel.
          await page.evaluate(() => window.scrollBy(0, 500));
        } else {
          await page.mouse.move(width - 10, 500);
          await page.mouse.wheel(0, 500);
        }
        assert.equal(await page.evaluate(() => scrollY), lockedY);
        await close.click();
        assert.equal(await page.evaluate(() => document.body.style.position), "");
        await page.screenshot({ path: path.join(output, `${engine.name()}-${width}-menu-closed.png`) });

        // Overlay, Escape, navigation and desktop resize must all release locks.
        await trigger.click();
        await page.locator("[data-mobile-overlay]").click({ position: { x: width - 10, y: 200 } });
        await trigger.click();
        await page.keyboard.press("Escape");
        assert.equal(await page.evaluate(() => document.body.style.overflow), "");
        await trigger.click();
        await page.getByRole("navigation", { name: "Main navigation" }).getByRole("link", { name: "Tìm kiếm & Thư viện", exact: true }).click();
        await page.waitForFunction(() => document.body.style.position !== "fixed");
        await page.evaluate(() => window.scrollTo(0, 400));
        const savedY = await page.evaluate(() => scrollY);
        await trigger.click();
        await page.keyboard.press("Escape");
        assert.equal(await page.evaluate(() => scrollY), savedY);
        await trigger.click();
        await page.setViewportSize({ width: 1440, height: 900 });
        await page.waitForFunction(() => document.body.style.position !== "fixed");
      } else {
        await page.getByRole("button", { name: "Thu gọn sidebar", exact: true }).first().click();
        assertLayout(await measure(page), width);
      }
      assert.deepEqual(errors, []);
      report.push({ engine: engine.name(), width, closed, opened, errors });
      await context.close();
      console.log(`PASS ${engine.name()} ${width}px`);
    }
  } finally {
    await browser.close();
    await writeFile(path.join(output, "results.json"), JSON.stringify(report, null, 2));
  }
}
