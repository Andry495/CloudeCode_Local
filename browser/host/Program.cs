using System.Net;
using System.Text;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace CloudeCode.BrowserHost;

internal static class Program
{
    [STAThread]
    private static void Main()
    {
        Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new HostForm());
    }
}

internal sealed class HostForm : Form
{
    private const int Port = 8768;
    private const string Agent =
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36 Edg/142.0.0.0";

    private static readonly Dictionary<string, string> Sites = new(StringComparer.OrdinalIgnoreCase)
    {
        ["deepseek"] = "https://chat.deepseek.com/",
        ["alice"] = "https://alice.yandex.ru/",
        ["gigachat"] = "https://giga.chat/",
    };

    private readonly string _root;
    private readonly Dictionary<string, WebView2> _views = new(StringComparer.OrdinalIgnoreCase);
    private readonly HttpListener _listener = new();
    private readonly Label _status;
    private int _busy;

    public HostForm()
    {
        _root = FindRoot();
        Text = "CloudeCode — вход в сети";
        Width = 1100;
        Height = 820;
        StartPosition = FormStartPosition.CenterScreen;
        _status = new Label
        {
            Dock = DockStyle.Top,
            Height = 48,
            Padding = new Padding(8),
            Text = "Войдите один раз на странице сайта: DeepSeek через Google, Алиса через Яндекс, ГигаЧат по телефону.",
        };
        Controls.Add(_status);
        foreach (var name in Sites.Keys)
        {
            var view = new WebView2 { Dock = DockStyle.Fill, Visible = false };
            _views[name] = view;
            Controls.Add(view);
        }
        Load += async (_, _) => await StartAsync();
        FormClosed += (_, _) => StopListener();
    }

    private static string FindRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null)
        {
            if (File.Exists(Path.Combine(dir.FullName, "START.bat")))
                return dir.FullName;
            dir = dir.Parent;
        }
        throw new InvalidOperationException("Не найден корень проекта со START.bat");
    }

    private async Task StartAsync()
    {
        var path = Path.Combine(_root, "cache", "run", "host.json");
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        await File.WriteAllTextAsync(path, JsonSerializer.Serialize(new { pid = Environment.ProcessId, port = Port }));
        _listener.Prefixes.Add($"http://127.0.0.1:{Port}/");
        _listener.Start();
        _ = Task.Run(ListenAsync);
        SetStatus("Окно входа слушает 127.0.0.1:" + Port);
    }

    private void StopListener()
    {
        try
        {
            _listener.Stop();
        }
        catch (ObjectDisposedException)
        {
        }
        var path = Path.Combine(_root, "cache", "run", "host.json");
        if (File.Exists(path))
            File.Delete(path);
    }

    private void SetStatus(string text)
    {
        if (InvokeRequired)
        {
            BeginInvoke(() => _status.Text = text);
            return;
        }
        _status.Text = text;
    }

    private async Task ListenAsync()
    {
        while (_listener.IsListening)
        {
            HttpListenerContext context;
            try
            {
                context = await _listener.GetContextAsync();
            }
            catch (HttpListenerException)
            {
                return;
            }
            catch (ObjectDisposedException)
            {
                return;
            }
            _ = Task.Run(() => HandleAsync(context));
        }
    }

    private async Task HandleAsync(HttpListenerContext context)
    {
        var path = context.Request.Url?.AbsolutePath ?? "/";
        try
        {
            if (path == "/health")
            {
                await WriteJson(context, 200, new { ok = true, port = Port, busy = _busy > 0 });
                return;
            }
            var body = await ReadBody(context.Request);
            var provider = BodyString(body, "provider");
            if (path == "/open")
            {
                var result = await Ui(() => OpenAsync(provider));
                await WriteJson(context, 200, result);
                return;
            }
            if (path == "/ask")
            {
                if (Interlocked.CompareExchange(ref _busy, 1, 0) != 0)
                {
                    await WriteJson(context, 503, new { ok = false, text = "Предыдущий запрос к окну ещё не закончился." });
                    return;
                }
                try
                {
                    var prompt = BodyString(body, "prompt");
                    var result = await Ui(() => AskAsync(provider, prompt));
                    await WriteJson(context, 200, result);
                }
                finally
                {
                    Interlocked.Exchange(ref _busy, 0);
                }
                return;
            }
            await WriteJson(context, 404, new { ok = false, text = "неизвестный путь" });
        }
        catch (Exception ex)
        {
            try
            {
                await WriteJson(context, 500, new { ok = false, text = ex.Message });
            }
            catch (HttpListenerException)
            {
            }
        }
    }

    private async Task<object> OpenAsync(string provider)
    {
        var core = await EnsureView(provider);
        SetStatus(Caption(provider));
        ShowProvider(provider);
        Activate();
        var probe = await Probe(core);
        return new
        {
            ok = true,
            provider,
            url = core.Source,
            logged_in = IsLoggedIn(provider, probe),
            composer = Flag(probe, "composer"),
            token = Flag(probe, "token"),
            alice = Flag(probe, "alice"),
            phone = Flag(probe, "phone"),
        };
    }

    private async Task<object> AskAsync(string provider, string prompt)
    {
        if (string.IsNullOrWhiteSpace(prompt))
            return new { ok = false, text = "пустой запрос" };
        var core = await EnsureView(provider);
        ShowProvider(provider);
        if (!IsLoggedIn(provider, await Probe(core)))
        {
            Activate();
            var text = "Нужен вход. " + Caption(provider);
            SetStatus(text);
            return new { ok = false, text };
        }
        SetStatus($"{provider}: отправка, {prompt.Length} символов");
        var before = await Page(core, ReadStateJs);
        var state = Parse(before);
        if (!state.TryGetProperty("box", out var box) || box.ValueKind != JsonValueKind.Object)
            return new { ok = false, text = "Поле ввода не найдено. Откройте чат в окне входа." };
        await ClickBox(core, box);
        await Key(core, "a", 65, 2);
        await Key(core, "Backspace", 8, 0);
        await core.CallDevToolsProtocolMethodAsync("Input.insertText", JsonSerializer.Serialize(new { text = prompt }));
        await Task.Delay(300);
        var placed = Parse(await Page(core, "(() => { const el = window.__ccInput; return JSON.stringify({len: el ? ((el.value || el.innerText || '').length) : 0}); })()"));
        var got = placed.TryGetProperty("len", out var len) ? len.GetInt32() : 0;
        if (got < Math.Min(prompt.Length, 20))
            return new { ok = false, text = $"Поле ввода приняло {got} из {prompt.Length} символов." };
        await Key(core, "Enter", 13, 0, "\r");
        await Task.Delay(500);
        var still = Parse(await Page(core, "(() => { const el = window.__ccInput; return JSON.stringify({len: el ? ((el.value || el.innerText || '').length) : 0}); })()"));
        if (still.TryGetProperty("len", out var left) && left.GetInt32() > prompt.Length / 2)
        {
            if (state.TryGetProperty("send", out var send) && send.ValueKind == JsonValueKind.Object)
                await ClickBox(core, send);
        }
        var answer = await WaitAnswer(core, before, prompt);
        SetStatus(answer.ok ? $"{provider}: ответ {answer.text.Length} символов" : answer.text);
        return new { answer.ok, answer.text };
    }

    private async Task<(bool ok, string text)> WaitAnswer(CoreWebView2 core, string beforeJson, string prompt)
    {
        var before = TextOf(Parse(beforeJson), "joined");
        var last = "";
        var stable = 0;
        var started = Environment.TickCount64;
        while (Environment.TickCount64 - started < 90000)
        {
            await Task.Delay(700);
            var now = Parse(await Page(core, ReadStateJs));
            var fresh = Fresh(TextOf(now, "joined"), before, prompt);
            var generating = now.TryGetProperty("generating", out var flag) && flag.ValueKind == JsonValueKind.True;
            if (generating || fresh.Length == 0 || (fresh.Length < 8 && Environment.TickCount64 - started < 20000))
            {
                stable = 0;
                last = fresh;
                continue;
            }
            stable = fresh == last ? stable + 1 : 0;
            last = fresh;
            if (stable >= 3)
                return (true, last);
        }
        return last.Length > 0
            ? (true, last)
            : (false, "Сайт не показал ответ. Проверьте, что сообщение ушло в чат.");
    }

    private static string Fresh(string joined, string before, string prompt)
    {
        var fresh = joined.StartsWith(before, StringComparison.Ordinal) ? joined[before.Length..].Trim() : joined.Trim();
        if (fresh.StartsWith(prompt, StringComparison.Ordinal))
            fresh = fresh[prompt.Length..].Trim();
        return fresh;
    }

    private async Task<CoreWebView2> EnsureView(string provider)
    {
        if (!Sites.TryGetValue(provider, out var url))
            throw new InvalidOperationException("Неизвестная сеть: " + provider);
        var view = _views[provider];
        if (view.CoreWebView2 is null)
        {
            var folder = Path.Combine(_root, "cache", "webview", provider.ToLowerInvariant());
            Directory.CreateDirectory(folder);
            var env = await CoreWebView2Environment.CreateAsync(null, folder);
            await view.EnsureCoreWebView2Async(env);
            var created = view.CoreWebView2 ?? throw new InvalidOperationException("WebView2 не создался");
            created.Settings.UserAgent = Agent;
            created.NewWindowRequested += (_, e) =>
            {
                e.Handled = true;
                if (!string.IsNullOrWhiteSpace(e.Uri))
                    created.Navigate(e.Uri);
            };
        }
        var current = view.CoreWebView2!.Source ?? "";
        if (!current.StartsWith(url, StringComparison.OrdinalIgnoreCase))
            await Navigate(view.CoreWebView2, url);
        return view.CoreWebView2!;
    }

    private static async Task Navigate(CoreWebView2 core, string url)
    {
        var done = new TaskCompletionSource<bool>();
        void Handler(object? sender, CoreWebView2NavigationCompletedEventArgs e)
        {
            core.NavigationCompleted -= Handler;
            done.TrySetResult(e.IsSuccess);
        }
        core.NavigationCompleted += Handler;
        core.Navigate(url);
        var finished = await Task.WhenAny(done.Task, Task.Delay(30000));
        if (finished != done.Task)
            throw new TimeoutException("Страница не открылась: " + url);
    }

    private async Task<JsonElement> Probe(CoreWebView2 core)
    {
        return Parse(await Page(core, ProbeJs));
    }

    private static bool Flag(JsonElement probe, string name)
    {
        return probe.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.True;
    }

    private static bool IsLoggedIn(string provider, JsonElement probe)
    {
        var composer = Flag(probe, "composer");
        var token = Flag(probe, "token");
        var alice = Flag(probe, "alice");
        var phone = Flag(probe, "phone");
        return provider.ToLowerInvariant() switch
        {
            "deepseek" => token,
            "alice" => alice,
            "gigachat" => composer && !phone,
            _ => false,
        };
    }

    private void ShowProvider(string provider)
    {
        foreach (var pair in _views)
            pair.Value.Visible = pair.Key.Equals(provider, StringComparison.OrdinalIgnoreCase);
        if (WindowState == FormWindowState.Minimized)
            WindowState = FormWindowState.Normal;
        Show();
    }

    private static async Task ClickBox(CoreWebView2 core, JsonElement box)
    {
        var x = box.GetProperty("x").GetDouble();
        var y = box.GetProperty("y").GetDouble();
        if (x < 1 || y < 1)
            return;
        await core.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent", JsonSerializer.Serialize(new { type = "mouseMoved", x, y }));
        await core.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent", JsonSerializer.Serialize(new { type = "mousePressed", x, y, button = "left", clickCount = 1 }));
        await core.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent", JsonSerializer.Serialize(new { type = "mouseReleased", x, y, button = "left", clickCount = 1 }));
    }

    private static async Task Key(CoreWebView2 core, string key, int code, int modifiers, string? text = null)
    {
        var down = new Dictionary<string, object?>
        {
            ["type"] = "keyDown",
            ["key"] = key,
            ["windowsVirtualKeyCode"] = code,
            ["nativeVirtualKeyCode"] = code,
            ["modifiers"] = modifiers,
        };
        if (text is not null)
            down["text"] = text;
        var up = new Dictionary<string, object?>
        {
            ["type"] = "keyUp",
            ["key"] = key,
            ["windowsVirtualKeyCode"] = code,
            ["nativeVirtualKeyCode"] = code,
            ["modifiers"] = modifiers,
        };
        await core.CallDevToolsProtocolMethodAsync("Input.dispatchKeyEvent", JsonSerializer.Serialize(down));
        await core.CallDevToolsProtocolMethodAsync("Input.dispatchKeyEvent", JsonSerializer.Serialize(up));
    }

    private static async Task<string> Page(CoreWebView2 core, string script)
    {
        var raw = await core.ExecuteScriptAsync(script);
        if (string.IsNullOrWhiteSpace(raw) || raw == "null")
            return "{}";
        var value = JsonSerializer.Deserialize<string>(raw);
        return string.IsNullOrWhiteSpace(value) ? "{}" : value;
    }

    private static JsonElement Parse(string json)
    {
        using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(json) ? "{}" : json);
        return doc.RootElement.Clone();
    }

    private static string TextOf(JsonElement json, string name)
    {
        return json.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? ""
            : "";
    }

    private Task<T> Ui<T>(Func<Task<T>> work)
    {
        var done = new TaskCompletionSource<T>();
        BeginInvoke(async () =>
        {
            try
            {
                done.TrySetResult(await work());
            }
            catch (Exception ex)
            {
                done.TrySetException(ex);
            }
        });
        return done.Task;
    }

    private static async Task<JsonElement> ReadBody(HttpListenerRequest request)
    {
        if (!request.HasEntityBody)
            return JsonDocument.Parse("{}").RootElement.Clone();
        using var reader = new StreamReader(request.InputStream, request.ContentEncoding ?? Encoding.UTF8);
        var text = await reader.ReadToEndAsync();
        using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(text) ? "{}" : text);
        return doc.RootElement.Clone();
    }

    private static string BodyString(JsonElement body, string name)
    {
        return body.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? ""
            : "";
    }

    private static async Task WriteJson(HttpListenerContext context, int status, object payload)
    {
        var bytes = JsonSerializer.SerializeToUtf8Bytes(payload);
        context.Response.StatusCode = status;
        context.Response.ContentType = "application/json; charset=utf-8";
        context.Response.ContentLength64 = bytes.Length;
        await context.Response.OutputStream.WriteAsync(bytes);
        context.Response.Close();
    }

    private static string Caption(string provider)
    {
        return provider.ToLowerInvariant() switch
        {
            "deepseek" => "DeepSeek: войдите через Google в открытом окне.",
            "alice" => "Алиса: войдите через Яндекс в открытом окне.",
            "gigachat" => "ГигаЧат: подтвердите телефон в открытом окне.",
            _ => provider,
        };
    }

    private const string ProbeJs = """
        (() => {
          const composer = [...document.querySelectorAll('textarea, [contenteditable="true"]')].find((el) => el.offsetParent !== null);
          let token = false;
          try {
            const raw = localStorage.getItem('userToken');
            if (raw && raw !== 'null') {
              const parsed = JSON.parse(raw);
              const value = typeof parsed === 'string' ? parsed : parsed && (parsed.value || parsed.token || parsed.access_token);
              token = Boolean(value);
            }
          } catch (e) {
            token = false;
          }
          let alice = false;
          try { alice = localStorage.getItem('hasAuth') === 'true'; } catch (e) {}
          const phone = [...document.querySelectorAll('input')].some((el) => el.offsetParent && (el.type === 'tel' || /phone|тел/i.test((el.name || '') + (el.placeholder || ''))));
          return JSON.stringify({ composer: Boolean(composer), token, alice, phone });
        })()
        """;

    private const string ReadStateJs = """
        (() => {
          const input = [...document.querySelectorAll('textarea, [contenteditable="true"]')].filter((el) => el.offsetParent !== null).pop() || null;
          window.__ccInput = input;
          const rect = input ? input.getBoundingClientRect() : null;
          const root = input ? (input.closest('form') || input.parentElement) : null;
          const buttons = root ? [...root.querySelectorAll('button')].filter((button) => !button.disabled && button.offsetParent) : [];
          const labeled = buttons.find((button) => /send|отправ/i.test((button.getAttribute('aria-label') || '') + ' ' + (button.innerText || '')));
          const send = labeled || buttons[buttons.length - 1] || null;
          const sendRect = send ? send.getBoundingClientRect() : null;
          const found = [...document.querySelectorAll(".ds-markdown, [class*='markdown'], [class*='Markdown'], [data-testid*='message']")];
          const top = found.filter((node) => !found.some((other) => other !== node && other.contains(node)));
          const rows = top.map((node) => {
            const text = (node.innerText || '').trim();
            const files = [...node.querySelectorAll('img, video, source, a')].map((el) => {
              if (el.tagName === 'IMG') {
                const width = el.naturalWidth || el.clientWidth || 0;
                if (width && width < 64) return '';
              }
              const url = el.currentSrc || el.src || el.href || '';
              if (!/^https?:|^blob:/i.test(url)) return '';
              return 'файл: ' + url;
            }).filter((line, index, all) => line && all.indexOf(line) === index);
            return [text, ...files].filter(Boolean).join('\n');
          }).filter((text) => text.length > 1);
          const generating = [...document.querySelectorAll('button')].some((button) => button.offsetParent && /stop|останов/i.test((button.getAttribute('aria-label') || '') + ' ' + (button.innerText || '')));
          const box = rect ? { x: rect.x + rect.width / 2, y: rect.y + Math.min(rect.height / 2, 30) } : null;
          const sendBox = sendRect ? { x: sendRect.x + sendRect.width / 2, y: sendRect.y + sendRect.height / 2 } : null;
          return JSON.stringify({ joined: rows.join('\n'), box, send: sendBox, generating });
        })()
        """;
}
