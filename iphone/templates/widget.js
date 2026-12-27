// UsageWidget for Scriptable. SPDX-License-Identifier: MIT
// Widget parameter (optional): names of the accounts to show, separated by commas.
const DATA_URL = "__URL__";
const LANGUAGE = "__LANGUAGE__";
const CLEAR = true; // false: plain white or black background
const STALE_MINUTES = 60; // older readings show a mark and their time

const TEXT = {
  en: { offline: "No connection", update: "Update Scriptable", none: "No account with that name", days: ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
    date: (d) => `${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getMonth()]} ${d.getDate()}`, percent: (p) => `${p}%` },
  es: { offline: "Sin conexión", update: "Actualiza Scriptable", none: "No hay ninguna cuenta con ese nombre", days: ["dom", "lun", "mar", "mié", "jue", "vie", "sáb"],
    date: (d) => `${d.getDate()} ${["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"][d.getMonth()]}`, percent: (p) => `${p}\u00a0%` },
}[LANGUAGE];

// The clear background exists since iOS 27.2. Inside the app there is no wallpaper behind it.
const [ios, minor = 0] = Device.systemVersion().split(".").map(Number);
const clear = CLEAR && config.runsInWidget && (ios > 27 || (ios === 27 && minor >= 2));

const white = (alpha) => new Color("#ffffff", alpha);
const ink = clear ? white(1) : Color.dynamic(new Color("#000000"), white(1));
const soft = clear ? white(0.75) : Color.dynamic(new Color("#3c3c43", 0.7), new Color("#ebebf5", 0.62));
const track = clear ? white(0.28) : new Color("#787880", 0.24);
const levelColor = (p) => (p >= 90 ? Color.red() : p >= 70 ? Color.orange() : Color.green());

async function load() {
  const files = FileManager.local();
  const copy = files.joinPath(files.documentsDirectory(), "usage-widget.json");
  try {
    const request = new Request(DATA_URL);
    request.timeoutInterval = 10;
    const data = await request.loadJSON();
    if (!Array.isArray(data.accounts)) throw new Error("unexpected answer");
    files.writeString(copy, JSON.stringify(data));
    return data.accounts;
  } catch (e) {
    return files.fileExists(copy) ? JSON.parse(files.readString(copy)).accounts : null;
  }
}

function clock(date) {
  const f = new DateFormatter(); // follows the 12 or 24 hour setting of the iPhone
  f.useNoDateStyle();
  f.useShortTimeStyle();
  return f.string(date);
}
function when(date) {
  const now = new Date();
  if (date.toDateString() === now.toDateString()) return clock(date);
  return Math.abs(date - now) < 6 * 86400000 ? `${TEXT.days[date.getDay()]} ${clock(date)}` : TEXT.date(date);
}

const isStale = (a) => a.read_at !== null && Date.now() - new Date(a.read_at) > STALE_MINUTES * 60000;

// Two fixed places: the session first, the week or the month second.
function places(account) {
  const result = [null, null];
  for (const l of account.limits) {
    const reset = l.resets_at ? new Date(l.resets_at) : null;
    const over = reset && reset <= new Date();
    // After the reset it is 0, but only if the reading is recent enough to trust it
    const item = { symbol: l.kind === "session" ? "clock" : "calendar", percent: !over ? l.percent : isStale(account) ? null : 0, reset: reset && !over ? when(reset) : null };
    const wanted = l.kind === "session" ? 0 : 1;
    const free = result[wanted] ? 1 - wanted : wanted;
    if (!result[free]) result[free] = item;
  }
  return result[0] || result[1] ? result : [null, { symbol: "calendar", percent: null, reset: null }];
}
const limitsOf = (account) => places(account).filter(Boolean);
const fullest = (account) => limitsOf(account).reduce((a, b) => ((b.percent ?? -1) > (a.percent ?? -1) ? b : a));
const percentText = (p) => (p === null ? "–" : TEXT.percent(p));

function text(parent, value, font, color = ink) {
  const t = parent.addText(value);
  t.font = font;
  t.textColor = color;
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.7;
  return t;
}
function symbol(parent, name, size, color) {
  const i = parent.addImage(SFSymbol.named(name).image);
  i.imageSize = new Size(size, size);
  i.tintColor = color;
}
function row(parent, width) {
  const s = parent.addStack();
  s.size = new Size(width, 0);
  s.centerAlignContent();
  return s;
}
function column(parent) {
  const s = parent.addStack();
  s.layoutVertically();
  return s;
}
const symbolFor = (l) => (l.percent >= 90 ? "exclamationmark.triangle.fill" : l.symbol);
const bigNumber = (parent, l, size) => text(parent, percentText(l.percent), Font.lightSystemFont(size));

function title(parent, account, width, size, showTime = true) {
  const r = row(parent, width);
  text(r, account.name, Font.semiboldSystemFont(size));
  if (showTime) r.addSpacer();
  if (isStale(account)) {
    if (!showTime) r.addSpacer(4);
    symbol(r, "icloud.slash", 11, soft);
    if (showTime) {
      r.addSpacer(3);
      text(r, when(new Date(account.read_at)), Font.systemFont(11), soft);
    }
  }
  if (!showTime) r.addSpacer();
}
function ring(parent, l, size) {
  const r = parent.addProgress(l.percent ?? 0, { style: "circular", progressColor: levelColor(l.percent), trackColor: track, thickness: Math.round(size / 9) });
  r.size = new Size(size, size);
  symbol(r, symbolFor(l), Math.round(size * 0.39), l.percent >= 90 ? Color.red() : ink);
}
// Ring with the number and the reset time beside it
function gauge(parent, l, width, size, numberSize) {
  const r = row(parent, width);
  ring(r, l, size);
  r.addSpacer(10);
  const c = column(r);
  bigNumber(c, l, numberSize);
  if (l.reset) text(c, l.reset, Font.systemFont(11), soft);
  r.addSpacer();
}
// Symbol and number, where a ring does not fit
function compact(parent, l, width) {
  const r = row(parent, width);
  symbol(r, symbolFor(l), 12, l.percent >= 70 ? levelColor(l.percent) : soft);
  r.addSpacer(4);
  bigNumber(r, l, 16);
  r.addSpacer();
}

function small(w, accounts) {
  accounts.forEach((a, i) => {
    if (i) w.addSpacer();
    if (accounts.length === 1) return stacked(w, a, 126);
    if (accounts.length === 2) {
      title(w, a, 126, 13);
      w.addSpacer(5);
      const r = row(w, 126);
      for (const l of limitsOf(a)) compact(r, l, 63);
      r.addSpacer();
      return;
    }
    const r = row(w, 126);
    title(r, a, 54, 13, false);
    r.addSpacer(4);
    compact(r, fullest(a), 68);
  });
}
function stacked(parent, account, width) {
  title(parent, account, width, 13);
  for (const l of limitsOf(account)) {
    parent.addSpacer(9);
    gauge(parent, l, width, 44, 26);
  }
}
function medium(w, accounts) {
  if (accounts.length === 1) {
    title(w, accounts[0], 306, 13);
    w.addSpacer();
    const r = row(w, 306);
    for (const l of limitsOf(accounts[0])) gauge(r, l, 153, 64, 34);
    r.addSpacer();
    w.addSpacer();
  } else if (accounts.length === 2) {
    const r = w.addStack();
    accounts.forEach((a, i) => {
      if (i) r.addSpacer(24);
      stacked(column(r), a, 141);
    });
  } else {
    accounts.forEach((a, i) => {
      if (i) w.addSpacer();
      const r = row(w, 306);
      title(r, a, 130, 15, false);
      r.addSpacer(4);
      for (const l of places(a)) {
        const cell = row(r, 86);
        if (l) {
          ring(cell, l, 26);
          cell.addSpacer(7);
          bigNumber(cell, l, 17);
        }
        cell.addSpacer();
      }
    });
  }
}
function large(w, accounts) {
  accounts.forEach((a, i) => {
    if (i) w.addSpacer();
    if (accounts.length > 2) {
      title(w, a, 306, 15);
      w.addSpacer(7);
      const r = row(w, 306);
      for (const l of limitsOf(a)) gauge(r, l, 153, 44, 26);
      r.addSpacer();
      return;
    }
    title(w, a, 306, 17);
    for (const l of limitsOf(a)) {
      w.addSpacer(10);
      const r = row(w, 306);
      ring(r, l, 52);
      r.addSpacer(14);
      bigNumber(r, l, 34);
      r.addSpacer();
      if (l.reset) text(r, l.reset, Font.systemFont(15), soft);
    }
  });
  if (accounts.length === 1) w.addSpacer();
}
function lockScreen(w, accounts) {
  for (const a of accounts) {
    const numbers = limitsOf(a).map((l) => percentText(l.percent)).join("  ");
    if (accounts.length < 3) {
      text(w, a.name, Font.semiboldSystemFont(13));
      text(w, numbers, Font.systemFont(13));
    } else text(w, `${a.name}  ${numbers}`, Font.systemFont(12));
  }
}

function build(all, family) {
  const w = new ListWidget();
  w.backgroundColor = Color.dynamic(new Color("#ffffff"), new Color("#1c1c1e"));
  if (clear) w.backgroundStyle = "transparent";
  w.refreshAfterDate = new Date(Date.now() + 15 * 60000);
  const message = (m) => (text(w, m, Font.systemFont(13), soft), w);
  if (!all) return message(TEXT.offline);
  const wanted = (args.widgetParameter ?? "").split(",").map((n) => n.trim().toLowerCase()).filter(Boolean);
  const accounts = all.filter((a) => !wanted.length || wanted.includes(a.name.toLowerCase())).slice(0, 4);
  if (!accounts.length) return message(TEXT.none);
  if (family === "accessoryRectangular") return lockScreen(w, accounts), w;
  if (!w.addProgress) return message(TEXT.update); // rings arrived in Scriptable 1.8
  w.setPadding(16, 16, 16, 16);
  ({ small, large }[family] ?? medium)(w, accounts);
  return w;
}

const widget = build(await load(), config.widgetFamily ?? "medium");
if (config.runsInWidget) Script.setWidget(widget);
else await widget.presentMedium();
Script.complete();
