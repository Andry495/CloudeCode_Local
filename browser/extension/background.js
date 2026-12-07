const BRIDGE = "http://127.0.0.1:8767";

const SITES = {
  deepseek: {
    urls: ["https://chat.deepseek.com/*"],
    open: "https://chat.deepseek.com/",
  },
  alice: {
    urls: ["https://alice.yandex.ru/*", "https://yandex.ru/alice*"],
    open: "https://alice.yandex.ru/",
  },
  gigachat: {
    urls: ["https://giga.chat/*"],
    open: "https://giga.chat/",
  },
};

let running = false;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function askOnPage(prompt) {
  function findInput() {
    const areas = [...document.querySelectorAll("textarea")].filter((el) => el.offsetParent !== null);
    if (areas.length) return areas[areas.length - 1];
    const edits = [...document.querySelectorAll('[contenteditable="true"], [role="textbox"]')].filter(
      (el) => el.offsetParent !== null
    );
    return edits.length ? edits[edits.length - 1] : null;
  }

  function answers() {
    const found = [
      ...document.querySelectorAll(
        ".ds-markdown, [class*='markdown'], [class*='Markdown'], [data-testid*='message']"
      ),
    ];
    const top = found.filter((node) => !found.some((other) => other !== node && other.contains(node)));
    return top.map((node) => (node.innerText || "").trim()).filter((text) => text.length > 1);
  }

  const started = Date.now();
  let input = null;
  while (Date.now() - started < 8000) {
    input = findInput();
    if (input) break;
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  if (!input) {
    return { ok: false, text: "Поле ввода не найдено. Откройте чат и проверьте, что вход выполнен." };
  }
  const beforeRows = answers();
  const beforeText = beforeRows.join("\n");
  function fieldText(el) {
    return el.tagName === "TEXTAREA" ? el.value || "" : el.innerText || "";
  }
  function putText(el, text) {
    el.focus();
    if (el.tagName === "TEXTAREA") {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
      setter.call(el, text);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      return;
    }
    el.innerText = text;
    el.dispatchEvent(new InputEvent("input", { bubbles: true, data: text, inputType: "insertText" }));
  }
  putText(input, prompt);
  await new Promise((resolve) => setTimeout(resolve, 300));
  if (fieldText(input).length < Math.min(prompt.length, 20)) {
    return { ok: false, text: "Поле ввода не приняло текст запроса." };
  }
  const root = input.closest("form") || document;
  const buttons = [...root.querySelectorAll("button")].filter(
    (button) => !button.disabled && button.offsetParent !== null
  );
  const labeled = buttons.find((button) =>
    /send|отправ/i.test((button.getAttribute("aria-label") || "") + " " + (button.innerText || ""))
  );
  const button = labeled || buttons[buttons.length - 1];
  if (button) button.click();
  else {
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true }));
  }
  let last = "";
  let stable = 0;
  const waitFrom = Date.now();
  while (Date.now() - waitFrom < 90000) {
    await new Promise((resolve) => setTimeout(resolve, 700));
    const rows = answers();
    const joined = rows.join("\n");
    let fresh = "";
    if (joined.startsWith(beforeText)) fresh = joined.slice(beforeText.length).trim();
    else if (rows.length > beforeRows.length) fresh = rows.slice(beforeRows.length).join("\n").trim();
    else if (rows.length && beforeRows.length && rows[rows.length - 1] !== beforeRows[beforeRows.length - 1]) {
      fresh = rows[rows.length - 1];
    }
    const generating = [...document.querySelectorAll("button")].some((button) => {
      const label = (button.getAttribute("aria-label") || "") + " " + (button.innerText || "");
      return button.offsetParent !== null && /stop|останов/i.test(label);
    });
    if (generating || !fresh || (fresh.length < 8 && Date.now() - waitFrom < 20000)) {
      stable = 0;
      last = fresh;
      continue;
    }
    if (fresh === last) stable += 1;
    else stable = 0;
    last = fresh;
    if (stable >= 3 && last) return { ok: true, text: last };
  }
  if (last) return { ok: true, text: last };
  return { ok: false, text: "Сайт не показал ответ. Проверьте, что сообщение ушло в чат." };
}

function waitForLoad(tabId) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      chrome.tabs.onUpdated.removeListener(onUpdated);
      resolve(false);
    }, 20000);
    function onUpdated(id, info) {
      if (id === tabId && info.status === "complete") {
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(onUpdated);
        resolve(true);
      }
    }
    chrome.tabs.onUpdated.addListener(onUpdated);
  });
}

async function tabFor(provider) {
  const site = SITES[provider] || SITES.deepseek;
  const found = await chrome.tabs.query({ url: site.urls });
  if (found.length) return found[0].id;
  const created = await chrome.tabs.create({ url: site.open, active: false });
  await waitForLoad(created.id);
  await sleep(1500);
  return created.id;
}

async function runJob(job) {
  const tabId = await tabFor(job.provider);
  const injected = await chrome.scripting.executeScript({
    target: { tabId },
    func: askOnPage,
    args: [job.prompt],
  });
  return (injected && injected[0] && injected[0].result) || { ok: false, text: "скрипт страницы не ответил" };
}

async function loop() {
  for (;;) {
    try {
      const response = await fetch(BRIDGE + "/bridge/next", { cache: "no-store" });
      if (!response.ok) {
        await sleep(2000);
        continue;
      }
      const job = await response.json();
      if (!job.id) continue;
      let result;
      try {
        result = await runJob(job);
      } catch (error) {
        result = { ok: false, text: String(error) };
      }
      await fetch(BRIDGE + "/bridge/result", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: job.id, ok: Boolean(result.ok), text: result.text || "" }),
      });
    } catch (error) {
      await sleep(2000);
    }
  }
}

function start() {
  if (running) return;
  running = true;
  loop().finally(() => {
    running = false;
  });
}

chrome.runtime.onInstalled.addListener(start);
chrome.runtime.onStartup.addListener(start);
chrome.alarms.create("tick", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(start);
start();
