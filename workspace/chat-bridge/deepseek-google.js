const fs = require("fs");
const http = require("http");
const path = require("path");
const { spawn } = require("child_process");

const root = path.resolve(__dirname, "..", "..");
const { chromium } = require(path.join(root, "runtime", "mcp", "node_modules", "playwright"));

function userDataDir() {
  return path.join(process.env.LOCALAPPDATA || "", "Google", "Chrome", "User Data");
}

function activePortFile() {
  return path.join(userDataDir(), "DevToolsActivePort");
}

function chromeExe() {
  const candidates = [
    path.join(process.env.PROGRAMFILES || "", "Google", "Chrome", "Application", "chrome.exe"),
    path.join(process.env["PROGRAMFILES(X86)"] || "", "Google", "Chrome", "Application", "chrome.exe"),
    path.join(process.env.LOCALAPPDATA || "", "Google", "Chrome", "Application", "chrome.exe"),
  ];
  return candidates.find((item) => item && fs.existsSync(item)) || "";
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function portOpen(port) {
  return new Promise((resolve) => {
    const request = http.get(`http://127.0.0.1:${port}/json/version`, (response) => {
      response.resume();
      resolve(response.statusCode === 200 || response.statusCode === 404);
    });
    request.on("error", () => resolve(false));
    request.setTimeout(800, () => {
      request.destroy();
      resolve(false);
    });
  });
}

async function debuggingReady() {
  const file = activePortFile();
  if (!fs.existsSync(file)) return false;
  const port = parseInt(fs.readFileSync(file, "utf8").split(/\r?\n/)[0], 10);
  if (!port) return false;
  return portOpen(port);
}

function openInspectPage() {
  const exe = chromeExe();
  if (!exe) throw new Error("На этом компьютере не найден Google Chrome.");
  spawn(exe, ["--new-window", "chrome://inspect/#remote-debugging"], { detached: true, stdio: "ignore" }).unref();
}

async function readToken(page) {
  try {
    const url = page.url() || "";
    if (!url.includes("deepseek.com")) return "";
    return await page.evaluate(() => {
      function pick(raw) {
        if (!raw) return "";
        const text = String(raw).trim();
        try {
          const parsed = JSON.parse(text);
          if (typeof parsed === "string") return parsed.trim();
          if (parsed && typeof parsed === "object") {
            return String(parsed.value || parsed.token || parsed.access_token || "").trim();
          }
        } catch (error) {
          return text;
        }
        return text;
      }
      const preferred = ["userToken", "token"];
      for (const key of preferred) {
        const value = pick(localStorage.getItem(key));
        if (value.length >= 40 && !value.includes(" ")) return value;
      }
      for (let index = 0; index < localStorage.length; index += 1) {
        const key = localStorage.key(index) || "";
        if (!/token/i.test(key)) continue;
        const value = pick(localStorage.getItem(key));
        if (value.length >= 40 && !value.includes(" ")) return value;
      }
      return "";
    });
  } catch (error) {
    return "";
  }
}

async function tokenFromBrowser(browser) {
  for (const context of browser.contexts()) {
    for (const page of context.pages()) {
      const token = await readToken(page);
      if (token) return token;
    }
  }
  const context = browser.contexts()[0];
  if (!context) return "";
  const page = await context.newPage();
  await page.goto("https://chat.deepseek.com/", { waitUntil: "domcontentloaded", timeout: 60000 });
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    const token = await readToken(page);
    if (token) return token;
    await sleep(1000);
  }
  return "";
}

async function main() {
  if (!fs.existsSync(userDataDir())) {
    throw new Error("Не найден профиль Chrome на этом компьютере.");
  }
  if (!await debuggingReady()) {
    openInspectPage();
    console.error("Слева внизу нажмите Remote debugging, не Devices. Включите Allow remote debugging for this browser instance.");
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline && !await debuggingReady()) await sleep(1000);
  }
  if (!await debuggingReady()) {
    throw new Error("В Chrome слева нажмите Remote debugging и включите Allow remote debugging for this browser instance.");
  }
  console.error("Подключаюсь к открытому Chrome. Если появится запрос Allow, нажмите его.");
  const browser = await chromium.connectOverCDP("chrome", { timeout: 180000 });
  const token = await tokenFromBrowser(browser);
  if (!token) {
    throw new Error("В открытом Chrome нет входа на chat.deepseek.com. Откройте сайт в этом же окне и войдите.");
  }
  process.stdout.write(token + "\n");
  console.error("Вход DeepSeek взят из открытого Chrome.");
}

main().catch((error) => {
  console.error(error && error.message ? error.message : String(error));
  process.exit(1);
});
