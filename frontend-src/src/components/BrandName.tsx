import { PRODUCT } from '@/app/product'

/** The product name, with its accent word in the primary colour (plain: one string, for titles and alt text). */
export function BrandName({ plain = false }: { plain?: boolean }) {
  return plain ? <>{`${PRODUCT.name} ${PRODUCT.accent}`.trim()}</> : <>{PRODUCT.name} <span className="text-primary">{PRODUCT.accent}</span></>
}
