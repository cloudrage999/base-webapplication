import { useLang } from '@/lib/i18n'

/** One-click English / Persian switch (also available in Personalise). */
export function LangToggle({ className }: { className?: string }) {
  const lang = useLang((s) => s.lang)
  const setLang = useLang((s) => s.setLang)
  return (
    <button type="button" data-no-i18n onClick={() => setLang(lang === 'fa' ? 'en' : 'fa')} aria-label="Language / زبان" title="English / فارسی"
      className={className ?? 'flex items-center rounded-lg px-2 py-1.5 text-xs font-bold text-gray-600 hover:bg-muted'}>
      {lang === 'fa' ? 'EN' : 'فا'}
    </button>
  )
}
