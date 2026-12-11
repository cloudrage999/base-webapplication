/** Visual Oracle Query Builder: the structured definition the browser sends (never SQL) and the module configuration.
 *  The server (backend/app/query_builder.py) validates every name against the Oracle dictionary and binds every value. */

export type ColKind = 'number' | 'text' | 'date' | 'datetime' | 'other'
export type Op =
  | '=' | '!=' | '>' | '>=' | '<' | '<='
  | 'LIKE' | 'NOT LIKE' | 'CONTAINS' | 'STARTS WITH' | 'ENDS WITH'
  | 'IN' | 'NOT IN' | 'BETWEEN' | 'NOT BETWEEN' | 'IS NULL' | 'IS NOT NULL'

export interface QbColumn { name: string; type: string; kind: ColKind; nullable?: boolean; comment?: string | null; operators: Op[] }
export interface QbTableInfo { owner: string; name: string; full: string; kind?: string; comment?: string | null }
export interface QbRelation { name: string; left: string; left_columns: string[]; right: string; right_columns: string[]; source: string }

export interface QbCondition { id: string; table?: string; column: string; operator: Op; value?: unknown; value2?: unknown; disabled?: boolean }
export interface QbGroup { id: string; op: 'AND' | 'OR'; items: (QbCondition | QbGroup)[]; negate?: boolean }
export const isGroup = (x: QbCondition | QbGroup): x is QbGroup => (x as QbGroup).items !== undefined

export interface QbTableRef { name: string; alias: string }
export interface QbSelect { table: string; column: string }
export interface QbJoin { left: string; right: string; type: 'INNER' | 'LEFT'; relation?: string }
export interface QbDefinition {
  tables: QbTableRef[]
  select: QbSelect[]
  joins?: QbJoin[]
  filters?: QbGroup
  order_by?: { table: string; column: string; dir: 'ASC' | 'DESC' }[]
  limit?: number
  offset?: number
}

export interface QbResultColumn { key: string; table: string; owner: string; column: string; type: string; kind: ColKind }
export interface QbResult {
  columns: QbResultColumn[]
  rows: unknown[][]
  row_count: number
  offset: number
  limit: number
  has_more: boolean
  total?: number
  duration_ms: number
  sql: string
}

/** What a calling module may do with the builder. The server enforces the profile; these only narrow the UI further. */
export interface QueryBuilderConfig {
  /** server-side profile: 'general' | 'scenario' | 'positions' */
  profile?: string
  /** tables offered (bare names); undefined = any table the profile allows */
  allowedTables?: string[]
  /** per table: the columns offered */
  allowedColumns?: Record<string, string[]>
  defaultTable?: string
  defaultColumns?: string[]
  multiTable?: boolean
  joins?: boolean
  maxRows?: number
  /** 'inline' shows the result grid; 'return' hands the result to onResult and shows only a summary */
  resultMode?: 'inline' | 'return'
  savedQueries?: boolean
  /** a key for recent tables / saved queries in this browser */
  storageKey?: string
  onResult?: (r: QbResult, def: QbDefinition) => void
}

let _n = 0
export const qbId = () => `q${Date.now().toString(36)}${(++_n).toString(36)}`
export const emptyGroup = (op: 'AND' | 'OR' = 'AND'): QbGroup => ({ id: qbId(), op, items: [] })

export const OP_LABEL: Record<Op, string> = {
  '=': 'equals', '!=': 'is not', '>': 'greater than', '>=': 'at least', '<': 'less than', '<=': 'at most',
  LIKE: 'matches pattern', 'NOT LIKE': 'does not match', CONTAINS: 'contains', 'STARTS WITH': 'starts with', 'ENDS WITH': 'ends with',
  IN: 'is one of', 'NOT IN': 'is none of', BETWEEN: 'between', 'NOT BETWEEN': 'not between', 'IS NULL': 'is empty', 'IS NOT NULL': 'is not empty',
}
export const OP_SYMBOL: Partial<Record<Op, string>> = { '=': '=', '!=': '≠', '>': '>', '>=': '≥', '<': '<', '<=': '≤' }
export const needsNoValue = (op: Op) => op === 'IS NULL' || op === 'IS NOT NULL'
export const isList = (op: Op) => op === 'IN' || op === 'NOT IN'
export const isRange = (op: Op) => op === 'BETWEEN' || op === 'NOT BETWEEN'

/** Strip UI-only ids before sending: the server only wants the definition. */
export function toWire(g: QbGroup | undefined): Record<string, unknown> | undefined {
  if (!g) return undefined
  const items = g.items.filter((x) => !(!isGroup(x) && x.disabled)).map((x) => (isGroup(x) ? toWire(x) : {
    ...(x.table ? { table: x.table } : {}), column: x.column, operator: x.operator,
    ...(needsNoValue(x.operator) ? {} : isRange(x.operator) ? { value: [x.value, x.value2] } : { value: x.value }),
  })).filter((x) => x && !('items' in (x as object) && ((x as { items: unknown[] }).items.length === 0)))
  return { op: g.op, items, ...(g.negate ? { negate: true } : {}) }
}

/** Rebuild UI ids for a stored filter (scenarios keep the wire form). */
export function fromWire(w: unknown): QbGroup {
  const g = (w ?? {}) as { op?: string; items?: unknown[]; negate?: boolean }
  return {
    id: qbId(), op: g.op === 'OR' ? 'OR' : 'AND', negate: !!g.negate,
    items: (g.items ?? []).map((x) => {
      const it = x as Record<string, unknown>
      if (Array.isArray(it.items)) return fromWire(it)
      const op = String(it.operator ?? '=') as Op
      const v = it.value
      return { id: qbId(), table: it.table as string | undefined, column: String(it.column ?? ''), operator: op,
        ...(isRange(op) && Array.isArray(v) ? { value: v[0], value2: v[1] } : { value: v }) }
    }),
  }
}

/** A readable one-line summary ("CIDADC is one of BRK001, BRK002 AND OWNERSHIPPOS > 0") for lists and tooltips. */
export function describeGroup(g: QbGroup | undefined, depth = 0): string {
  if (!g) return ''
  const parts = g.items.filter((x) => !(!isGroup(x) && x.disabled)).map((x) => {
    if (isGroup(x)) { const s = describeGroup(x, depth + 1); return s ? `(${s})` : '' }
    const col = x.column
    if (needsNoValue(x.operator)) return `${col} ${OP_LABEL[x.operator]}`
    if (isRange(x.operator)) return `${col} ${OP_LABEL[x.operator]} ${fmtV(x.value)} and ${fmtV(x.value2)}`
    if (isList(x.operator)) { const vs = Array.isArray(x.value) ? x.value : String(x.value ?? '').split(/[\r\n\t,;]+/).filter(Boolean); return `${col} ${OP_LABEL[x.operator]} ${vs.slice(0, 4).map(fmtV).join(', ')}${vs.length > 4 ? ` +${vs.length - 4}` : ''}` }
    return `${col} ${OP_SYMBOL[x.operator] ?? OP_LABEL[x.operator]} ${fmtV(x.value)}`
  }).filter(Boolean)
  const s = parts.join(` ${g.op} `)
  return g.negate && s ? `NOT (${s})` : s
}
const fmtV = (v: unknown) => (typeof v === 'number' ? String(v) : `'${String(v ?? '')}'`)

/** The operators the server allows per column kind (mirror of query_builder.operators_for, for columns known without a round trip). */
export function operatorsFor(kind: ColKind): Op[] {
  const cmp: Op[] = ['=', '!=', '>', '>=', '<', '<=']
  const nul: Op[] = ['IS NULL', 'IS NOT NULL']
  if (kind === 'number') return [...cmp, 'IN', 'NOT IN', 'BETWEEN', 'NOT BETWEEN', ...nul]
  if (kind === 'date' || kind === 'datetime') return [...cmp, 'BETWEEN', 'NOT BETWEEN', ...nul]
  if (kind === 'text') return ['=', '!=', 'CONTAINS', 'STARTS WITH', 'ENDS WITH', 'LIKE', 'NOT LIKE', 'IN', 'NOT IN', '>', '>=', '<', '<=', 'BETWEEN', 'NOT BETWEEN', ...nul]
  return ['=', '!=', ...nul]
}
