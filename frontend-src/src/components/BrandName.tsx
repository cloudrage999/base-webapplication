import { useLang } from '@/lib/i18n'

/** "Market Simulator" in English; in Persian the words are reversed to read «شبیه‌ساز بازار» (not translated word-by-word). */
export function BrandName({ plain = false }: { plain?: boolean }) {
  const lang = useLang((s) => s.lang)
  if (lang === 'fa') {
    return (
      <span dir="rtl" data-no-i18n>
        {plain ? 'شبیه‌ساز بازار' : <><span className="text-primary">شبیه‌ساز</span> بازار</>}
      </span>
    )
  }
  return plain ? <>Market Simulator</> : <>Market <span className="text-primary">Simulator</span></>
}
