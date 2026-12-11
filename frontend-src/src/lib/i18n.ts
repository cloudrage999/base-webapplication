import { create } from 'zustand'

/**
 * Interface language: English (the source language of every screen) or Persian (right-to-left).
 *
 * How it works: the Persian dictionary (src/i18n/fa.json, one entry per piece of UI text, ~2,100) is loaded only when
 * Persian is chosen. A small DOM translator then replaces the visible text of every text node and of the title /
 * placeholder / aria-label / alt attributes whose full text is in the dictionary, and keeps doing so for whatever React
 * renders later (MutationObserver). The English original of each node is remembered, so switching back restores it exactly.
 * Texts that are not in the dictionary (data, ids, user input) are left alone. The choice is stored per browser.
 */
export type Lang = 'en' | 'fa'
const KEY = 'marketSimLang_v1'

const read = (): Lang => { try { return localStorage.getItem(KEY) === 'fa' ? 'fa' : 'en' } catch { return 'en' } }

interface LangState { lang: Lang; setLang: (l: Lang) => void }
export const useLang = create<LangState>((set) => ({
  lang: read(),
  setLang: (lang) => { try { localStorage.setItem(KEY, lang) } catch { /* private mode */ } set({ lang }); void applyLang(lang) },
}))

type Dict = Record<string, string>
let dict: Dict | null = null
let observer: MutationObserver | null = null
const TEXT = new WeakMap<Text, { orig: string; shown: string }>()
const ATTRS = ['title', 'placeholder', 'aria-label', 'alt'] as const
const ATTR_STORE = new WeakMap<Element, Record<string, { orig: string; shown: string }>>()
const SKIP_TAGS = new Set(['SCRIPT', 'STYLE', 'CODE', 'PRE', 'NOSCRIPT', 'SVG', 'CANVAS'])
const SEPARATORS = [' · ', ': ', ' — ', ' - ', ' → ', ' / ']

const norm = (s: string) => s.replace(/\s+/g, ' ').trim()

// Sentences the server builds (team activity, notifications, sign-in notices) and UI text assembled with numbers.
// Names, titles and counts are kept as they are; known words inside are translated through the dictionary.
const KIND: Record<string, string> = {
  file: 'فایل', scenario: 'سناریو', 'database comparison report': 'گزارش مقایسهٔ پایگاه داده', 'db diff report': 'گزارش مقایسهٔ پایگاه داده',
  'orders file': 'فایل سفارش‌ها', 'hub config': 'پیکربندی هاب', 'DB config': 'پیکربندی پایگاه داده', folder: 'پوشه',
}
const ROLE: Record<string, string> = { owner: 'مالک', admin: 'مدیر', member: 'عضو', viewer: 'بیننده', read: 'خواندن', write: 'نوشتن', edit: 'ویرایش' }
const w = (x: string, t: Record<string, string>) => t[x] ?? dict?.[x] ?? x
const SENTENCES: [RegExp, (m: RegExpMatchArray) => string][] = [
  [/^(\S+) shared (.+?) "(.+)"(?: \(([^)]+)\))?(?: (with|in) (.+))?$/, (m) =>
    `${m[1]} ${w(m[2], KIND)} «${m[3]}»${m[4] ? ` (${w(m[4], ROLE)})` : ''} را${m[5] ? (m[5] === 'with' ? ' با ' : ' در ') + m[6] : ''} به اشتراک گذاشت`],
  [/^(\S+) created task "(.+)"(?: for (\S+))?$/, (m) => `${m[1]} وظیفهٔ «${m[2]}» را${m[3] ? ` برای ${m[3]}` : ''} ایجاد کرد`],
  [/^(\S+) assigned you task "(.+)"$/, (m) => `${m[1]} وظیفهٔ «${m[2]}» را به شما سپرد`],
  [/^(\S+) submitted a result for task "(.+)"( - waiting for your review)?$/, (m) => `${m[1]} نتیجهٔ وظیفهٔ «${m[2]}» را ارسال کرد${m[3] ? ' - در انتظار بازبینی شما' : ''}`],
  [/^(\S+) (approved|reopened) task "(.+)"$/, (m) => `${m[1]} وظیفهٔ «${m[3]}» را ${m[2] === 'approved' ? 'تأیید کرد' : 'دوباره باز کرد'}`],
  [/^(\S+) deleted (task|discussion) "(.+)"$/, (m) => `${m[1]} ${m[2] === 'task' ? 'وظیفهٔ' : 'گفتگوی'} «${m[3]}» را حذف کرد`],
  [/^(\S+) removed "(.+)" from the library$/, (m) => `${m[1]} «${m[2]}» را از کتابخانه حذف کرد`],
  [/^(\S+) changed sharing of "(.+)" to (\S+)$/, (m) => `${m[1]} اشتراک «${m[2]}» را به ${w(m[3], ROLE)} تغییر داد`],
  [/^(\S+) commented on (.+)$/, (m) => `${m[1]} روی ${m[2]} نظر داد`],
  [/^(\S+) created the group$/, (m) => `${m[1]} گروه را ایجاد کرد`],
  [/^(\S+) added you to a group to assign you a task$/, (m) => `${m[1]} شما را برای سپردن یک وظیفه به گروهی اضافه کرد`],
  [/^(\S+) added (\S+) as (\S+)$/, (m) => `${m[1]}، ${m[2]} را به‌عنوان ${w(m[3], ROLE)} اضافه کرد`],
  [/^(\S+) made (\S+) (\S+)$/, (m) => `${m[1]}، ${m[2]} را ${w(m[3], ROLE)} کرد`],
  [/^Signed in from another system: (.+?)\. Already active from: (.+) \((\d+) sessions?\)\.$/, (m) => `ورود از سیستم دیگر: ${m[1]}. از قبل فعال از: ${m[2]} (${m[3]} نشست).`],
  [/^\((\d+) unread\)$/, (m) => `(${m[1]} خوانده‌نشده)`],
  [/^(\d+) online$/, (m) => `${m[1]} آنلاین`],
  [/^(\d+) services? down$/, (m) => `${m[1]} سرویس از کار افتاده`],
  [/^(\d+) down$/, (m) => `${m[1]} از کار افتاده`],
  [/^load ([\d.]+)\/core$/, (m) => `بار ${m[1]} برای هر هسته`],
  [/^in ([\d,]+) rows compared$/, (m) => `در ${m[1]} ردیف مقایسه‌شده`],
  [/^Default limit (.+) per user$/, (m) => `سقف پیش‌فرض ${m[1]} برای هر کاربر`],
  [/^([\d,]+) collections, ([\d,]+) errors?$/, (m) => `${m[1]} جمع‌آوری، ${m[2]} خطا`],
  [/^average ↑ (.+) ↓ (.+)$/, (m) => `میانگین ↑ ${m[1]} ↓ ${m[2]}`],
  [/^Send to (\S+)$/, (m) => `ارسال به ${m[1]}`],
  [/^sync round trip ([\d.]+) ms$/, (m) => `رفت‌وبرگشت همگام‌سازی ${m[1]} میلی‌ثانیه`],
  [/^connected to hub '(.+)' \((.+)\)$/, (m) => `به هاب «${m[1]}» متصل شد (${m[2]})`],
  [/^(activated|saved|updated|deleted|created) (DB|hub) config '(.+)'$/, (m) =>
    `${{ activated: 'فعال‌سازی', saved: 'ذخیرهٔ', updated: 'به‌روزرسانی', deleted: 'حذف', created: 'ساخت' }[m[1]]} پیکربندی ${m[2] === 'DB' ? 'پایگاه داده' : 'هاب'} «${m[3]}»`],
  [/^(.+?) \((\d[\d,]*)\)$/, (m) => (dict?.[m[1]] ? `${dict[m[1]]} (${m[2]})` : '')],          // "Servers (5)"; "CFon (4)" is left alone
]

/** Translate one string, or return null when nothing in it is known. */
function translate(raw: string): string | null {
  if (!dict) return null
  const lead = raw.match(/^\s*/)![0], trail = raw.match(/\s*$/)![0]
  const core = norm(raw)
  if (!core || core.length > 600) return null
  const hit = dict[core]
  if (hit) return lead + hit + trail
  const pre = core.match(/^(Fold|Expand|Show the runs of|Open your profile \() ?(.+?)\)?$/)           // "Fold Link status", "Show the runs of big"
  if (pre) {
    const word: Record<string, string> = { Fold: 'جمع کردن', Expand: 'باز کردن', 'Show the runs of': 'نمایش اجراهای' }
    if (pre[1].startsWith('Open your profile')) return lead + 'باز کردن نمایه (' + pre[2] + ')' + trail
    const inner = dict[pre[2]] ?? pre[2]
    return lead + word[pre[1]] + ' ' + inner + trail
  }
  const num = core.match(/^([\d.,]+%?)\s+(.+)$/)                           // "12 orders", "3 sessions running"
  if (num && dict[num[2]]) return lead + num[1] + ' ' + dict[num[2]] + trail
  const numEnd = core.match(/^(.+?)\s+([\d.,]+)$/)                          // "Page 2"
  if (numEnd && dict[numEnd[1]]) return lead + dict[numEnd[1]] + ' ' + numEnd[2] + trail
  const withN = core.replace(/\d+/, '{n}')                                 // "Try again in 12 seconds." -> "Try again in {n} seconds."
  if (withN !== core && dict[withN]) return lead + dict[withN].replace('{n}', core.match(/\d+/)![0]) + trail
  if (/^[\S]+ [a-z]|^[\d(]|\(\d[\d,]*\)$|^(Signed|Default|load|in|average|Send|sync|activated|saved|updated|deleted|created)\b/.test(core)) {                     // cheap guard before the sentence patterns
    for (const [re, f] of SENTENCES) { const m = core.match(re); if (m) { const t = f(m); if (t) return lead + t + trail } }
  }
  const bullet = core.match(/^([·•▶✓✕!–—]) (.+)$/)                         // "· 30 orders", "▶ Segment 1"
  if (bullet) { const t = translate(bullet[2]); if (t) return lead + bullet[1] + ' ' + t.trim() + trail }
  for (const sep of SEPARATORS) {                                          // "Label: value", "A · B"
    if (!core.includes(sep)) continue
    const parts = core.split(sep)
    let any = false, freeText = false
    const out = parts.map((p) => {
      const t = dict![p] ?? translate(p)?.trim(); if (t) any = true
      else if (/[A-Za-z]{3,}/.test(p) && p.trim().split(/\s+/).length >= 3) freeText = true   // a user-written name such as "Smoke: 3000 limit orders"
      return t ?? p
    })
    if (any && !freeText) return lead + out.join(sep === ': ' ? ': ' : sep) + trail
  }
  return null
}

function skip(el: Element | null): boolean {
  for (let e = el; e; e = e.parentElement) {
    if (SKIP_TAGS.has(e.tagName.toUpperCase()) || e.hasAttribute('data-no-i18n') || (e as HTMLElement).isContentEditable) return true
  }
  return false
}

function doText(n: Text, on: boolean) {
  const rec = TEXT.get(n)
  const cur = n.nodeValue ?? ''
  if (rec && cur === rec.shown) { if (!on) { n.nodeValue = rec.orig; TEXT.delete(n) } return }   // our own change (or restore)
  const orig = cur                                                     // new text from React
  if (!on) { TEXT.delete(n); return }
  const t = translate(orig)
  if (t !== null && t !== orig) { TEXT.set(n, { orig, shown: t }); n.nodeValue = t } else TEXT.delete(n)
}

function doAttrs(el: Element, on: boolean) {
  let st = ATTR_STORE.get(el)
  for (const a of ATTRS) {
    const cur = el.getAttribute(a)
    if (cur === null) continue
    const rec = st?.[a]
    if (rec && cur === rec.shown) { if (!on) { el.setAttribute(a, rec.orig); delete st![a] } continue }
    if (!on) continue
    const t = translate(cur)
    if (t !== null && t !== cur) { st = st ?? {}; st[a] = { orig: cur, shown: t }; ATTR_STORE.set(el, st); el.setAttribute(a, t) }
  }
}

// a textarea's content is what the user typed; only its placeholder / title are translated
// attributes (tooltips) of <code>/<pre> are prose and are translated; only their text is data
const NO_ATTR_TAGS = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'CANVAS'])
function skipAttr(el: Element | null): boolean {
  for (let e = el; e; e = e.parentElement) {
    if (NO_ATTR_TAGS.has(e.tagName.toUpperCase()) || e.hasAttribute('data-no-i18n') || (e as HTMLElement).isContentEditable) return true
  }
  return false
}
const skipText = (el: Element | null) => skip(el) || el?.tagName === 'TEXTAREA'

function walk(root: Node, on: boolean) {
  if (root.nodeType === Node.TEXT_NODE) { if (!skipText(root.parentElement)) doText(root as Text, on); return }
  if (root.nodeType !== Node.ELEMENT_NODE) return
  const el = root as Element
  if (skipAttr(el)) return
  if (!skip(el)) doAttrs(el, on); else if (el.hasAttribute('title') || el.hasAttribute('aria-label')) doAttrs(el, on)
  const tw = document.createTreeWalker(el, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT)
  for (let n = tw.nextNode(); n; n = tw.nextNode()) {
    if (n.nodeType === Node.TEXT_NODE) { if (!skipText(n.parentElement)) doText(n as Text, on) }
    else if (!skipAttr(n as Element)) doAttrs(n as Element, on)
  }
}

let queue = new Set<Node>()
let scheduled = false
function flush() {
  scheduled = false
  const q = queue; queue = new Set()
  observer?.disconnect()                                               // our own edits must not re-trigger the observer
  try { for (const n of q) if (n.isConnected) { try { walk(n, true) } catch { /* one odd node must not stop the translator */ } } }
  finally { observe() }                                                // always re-arm, or every later screen would stay English
}
function observe() { observer?.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: [...ATTRS] }) }
function enqueue(n: Node) { queue.add(n); if (!scheduled) { scheduled = true; requestAnimationFrame(flush) } }

let origTitle = ''
export async function applyLang(lang: Lang) {
  const root = document.documentElement
  root.lang = lang
  root.dir = 'ltr'                                                     // the LAYOUT never mirrors; only Persian text itself runs right-to-left (index.css)
  root.classList.toggle('lang-fa', lang === 'fa')
  if (lang === 'fa') {
    if (!dict) dict = (await import('@/i18n/fa.json')).default as Dict
    if (!observer) observer = new MutationObserver((muts) => {
      for (const m of muts) {
        if (m.type === 'childList') m.addedNodes.forEach(enqueue)
        else if (m.type === 'characterData') enqueue(m.target)
        else if (m.type === 'attributes' && m.target.nodeType === Node.ELEMENT_NODE) enqueue(m.target)
      }
    })
    observer.disconnect()
    walk(document.body, true)
    origTitle = origTitle || document.title
    const t = translate(origTitle); if (t) document.title = t
    observe()
  } else {
    observer?.disconnect()
    walk(document.body, false)
    if (origTitle) document.title = origTitle
  }
}

/** Translate a string in code (toasts, dialogs built from variables). Returns the input unchanged in English. */
/** Text of an element as the developer wrote it (English), even while the page is shown in Persian: lets code that
 *  looks things up by label, like the tour, keep working in both languages. */
export function englishText(el: Element): string {
  let out = ''
  const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
  for (let n = w.nextNode() as Text | null; n; n = w.nextNode() as Text | null) out += (TEXT.get(n)?.orig ?? n.nodeValue ?? '') + ' '
  return out
}

export function t(s: string): string {
  return useLang.getState().lang === 'fa' ? translate(s) ?? s : s
}

/** Call once at start-up: applies the stored language. */
export function initLang() { void applyLang(useLang.getState().lang) }
