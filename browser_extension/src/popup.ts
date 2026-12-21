import {getSettings, saveSettings} from "./settings";
import {login, rename, normalizeServer, ApiError} from "./auth";
import "./style.css";

const app = document.querySelector<HTMLElement>("#app")!;
const setup = location.pathname.endsWith("setup.html");
let lang: "ru" | "en" = "ru";
const strings = {
  ru: {consent:"Согласие на сбор", explanation:"Gaze фиксирует имя хоста активной вкладки и время её использования. Сервер получает имя хоста, время начала и окончания и идентификатор сборщика. Пути, параметры и содержимое страниц не передаются.", agree:"Согласен", access:"Предоставить доступ", server:"Адрес сервера", password:"Пароль", login:"Войти", logout:"Выйти", pause:"Приостановить сбор", resume:"Продолжить сбор", name:"Имя сборщика", rename:"Сохранить имя", active:"Сбор активен", waiting:"Ожидается подключение к системе", revoke:"Отозвать согласие", queue:"В очереди", rejected:"Отклонено", lost:"Потеряно", error:"Не удалось выполнить действие. Проверьте адрес, доступ и соединение.", conflict:"Имя занято. Введите другое.", version:"Версия API отсутствует или несовместима.", denied:"Доступ не предоставлен."},
  en: {consent:"Collection consent", explanation:"Gaze records the hostname of the active tab and its usage time. The server receives the hostname, start and end times and collector ID. Paths, parameters and page contents are never sent.", agree:"I agree", access:"Grant access", server:"Server address", password:"Password", login:"Sign in", logout:"Sign out", pause:"Pause collection", resume:"Resume collection", name:"Collector name", rename:"Save name", active:"Collection active", waiting:"Waiting for connection", revoke:"Withdraw consent", queue:"Queued", rejected:"Rejected", lost:"Lost", error:"Action failed. Check the address, access and connection.", conflict:"Name already in use. Enter another name.", version:"API version is missing or incompatible.", denied:"Access was not granted."}
};
function element<K extends keyof HTMLElementTagNameMap>(tag: K, value = "") {
  const e = document.createElement(tag); e.textContent = value; return e;
}
function button(label: string, fn: () => Promise<void>) {
  const b = element("button", label); b.type = "button";
  b.onclick = () => { void fn().catch(showError); }; app.append(b); return b;
}
function input(label: string, value: string, type = "text") {
  const l = element("label", label); const i = element("input"); i.type = type; i.value = value;
  l.append(i); app.append(l); return i;
}
function showError(error: unknown) {
  app.querySelector("[role=alert]")?.remove();
  const t = strings[lang];
  const msg = error instanceof ApiError && error.code === "collector_name_conflict" ? t.conflict :
    error instanceof Error && error.message.startsWith("api_version_") ? t.version : t.error;
  const p = element("p", msg); p.setAttribute("role","alert"); app.append(p);
}
async function send(message: unknown) {
  const result = await chrome.runtime.sendMessage(message);
  if (result?.ok === false) throw new Error("background");
  return result;
}
async function patch(p: {consent?: boolean; paused?: boolean}) {
  await send({type:"settings", patch:p});
}
async function render() {
  const s = await getSettings(); lang = s.language;
  document.documentElement.lang = lang;
  const t = strings[lang]; app.replaceChildren(element("h1","Gaze"));
  const {update} = await chrome.storage.session.get("update");
  if (update && !setup) {
    const info = element("section");
    info.append(element("h2", lang === "ru" ? "Доступно обновление Gaze" : "Gaze update available"));
    info.append(element("p", (lang === "ru" ? "Установлена " : "Installed ") + chrome.runtime.getManifest().version + (lang === "ru" ? ", доступна " : ", available ") + update.version));
    info.append(element("p", update.notes || (lang === "ru" ? "Описание выпуска отсутствует." : "No release notes.")));
    const a = element("a", lang === "ru" ? "Скачать ZIP для этого браузера" : "Download ZIP for this browser");
    a.href = update.url; a.target = "_blank"; a.rel = "noopener noreferrer"; info.append(a); app.append(info);
  }
  if (!s.consent) {
    if (!setup) {
      if (s.token) button(t.logout, async () => { await send({type:"logout"}); await render(); });
      button(t.consent, async () => { await chrome.tabs.create({url:chrome.runtime.getURL("setup.html")}); });
      return;
    }
    app.append(element("h2",t.consent), element("p",t.explanation));
    button(t.agree, async () => { await patch({consent:true}); await render(); });
    return;
  }
  const hasTabs = await chrome.permissions.contains({permissions:["tabs"]});
  const revoke = async () => {
    await patch({consent:false});
    await chrome.permissions.remove({permissions:["tabs"]});
    await send({type:"stateChanged"}); await render();
  };
  if (!hasTabs) {
    button(t.access, async () => {
      const granted = await chrome.permissions.request({permissions:["tabs"]});
      if (granted) { await send({type:"stateChanged"}); await render(); }
      else { const p = element("p",t.denied); p.setAttribute("role","alert"); app.append(p); }
    });
    button(t.revoke, revoke);
    if (s.token) button(t.logout, async () => { await send({type:"logout"}); await render(); });
    if (!setup) button(t.consent, async () => { await chrome.tabs.create({url:chrome.runtime.getURL("setup.html")}); });
    return;
  }
  if (!s.token) {
    app.append(element("p",t.waiting));
    const server = input(t.server,s.serverUrl); server.placeholder = "https://gaze.example";
    const password = input(t.password,"","password"); password.autocomplete = "current-password";
    button(t.login, async () => {
      const base = normalizeServer(server.value);
      const u = new URL(base);
      const granted = await chrome.permissions.request({origins:[u.protocol + "//" + u.hostname + "/*"]});
      if (!granted) throw new Error("permission");
      const result = await navigator.locks.request("gaze-login", () => login(base,password.value));
      password.value = "";
      await send({type:"stateChanged"}); await render();
      if (result.prompt) app.querySelector<HTMLInputElement>("input[data-name]")?.focus();
    });
  } else {
    const status = await send({type:"status"}).catch(() => undefined);
    app.append(element("p",status?.active ? t.active : s.paused ? (lang === "ru" ? "Сбор приостановлен" : "Collection paused") : (lang === "ru" ? "Ожидается активная вкладка" : "Waiting for an active tab")));
    if (status) app.append(element("p",t.queue + ": " + status.pending + " · " + t.rejected + ": " + status.rejected + " · " + t.lost + ": " + status.lost));
    const name = input(t.name,s.collectorName); name.dataset.name = "true";
    if (s.namePrompt) button(lang === "ru" ? "Принять имя сервера" : "Accept server name", async () => {
      await saveSettings({namePrompt:false}); await render();
    });
    button(t.rename, async () => {
      try { await rename(name.value); }
      catch (error) {
        if (error instanceof ApiError && error.status === 401 && error.code === "session_invalid") {
          await render(); return;
        }
        throw error;
      }
      await render();
    });
    button(s.paused ? t.resume : t.pause, async () => { await patch({paused:!s.paused}); await render(); });
    button(t.logout, async () => { await send({type:"logout"}); await render(); });
  }
  button(t.revoke, revoke);
  const select = element("select");
  for (const [value,label] of [["ru","Русский"],["en","English"]]) {
    const opt = element("option",label); opt.value = value; select.append(opt);
  }
  select.value = lang;
  select.onchange = () => { void saveSettings({language:select.value as "ru"|"en"}).then(render).catch(showError); };
  app.append(select);
}
void render().catch(showError);
