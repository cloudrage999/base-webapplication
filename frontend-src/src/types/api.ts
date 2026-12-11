// Minimal typed surface for the endpoints this phase of the migration
// actually calls. Extend this file (not a new one) as later phases port
// Orders / Market View / Generate Orders / Configuration / Admin -- ask
// the backend team for the OpenAPI schema (FastAPI serves one at
// /openapi.json) and consider generating this file with
// openapi-typescript instead of hand-maintaining it once the surface
// grows much past this.

export type UserRole = 'admin' | 'user'

export interface LoginResponse {
  access_token: string
  user_id: number
  username: string
  role: UserRole
  must_change_password?: boolean
  device_token?: string | null
  /** the password was right; the authenticator code is asked next (no session yet) */
  mfa_required?: boolean
  mfa_token?: string
  /** the MFA policy covers this account: set up an authenticator app before the app opens */
  mfa_enroll_required?: boolean
}

export interface CaptchaConfig {
  enabled: boolean
  mode: 'hcaptcha' | 'simple'
  site_key?: string | null
}

export interface SimpleCaptchaChallenge {
  challenge_id: string
  /** the code as an SVG picture (data URI): the code itself never reaches the browser */
  image: string
  length: number
  question: string
}

export interface DashboardStatus {
  has_active_session: boolean
  active_hub_name?: string
  sender_port?: number | null
  receiver_port?: number | null
  sender: 'connected' | 'connecting' | 'disconnected'
  receiver: 'connected' | 'connecting' | 'disconnected'
  websocket_connected: boolean
  database: 'connected' | 'disconnected'
  database_latency_ms?: number
  redis: 'connected' | 'disconnected'
  redis_latency_ms?: number
  oracle_refdata: 'connected' | 'disconnected' | 'not_configured'
  oracle_latency_ms?: number
  kafka: 'connected' | 'disconnected'
}

export interface KafkaTopic {
  hub_name: string
  message_type: string
  message_count: number
}

export interface KafkaTopicsResponse {
  total_messages: number
  topics: KafkaTopic[]
}

export type LogSeverity = 'info' | 'warning' | 'error'

export interface LogEntry {
  created_at: string
  username?: string | null
  user_id?: number | null
  event_type: string
  severity: LogSeverity
  detail?: string | null
  ip_address?: string | null
}

export interface LogsResponse {
  entries: LogEntry[]
  visible_event_types?: string[]
}

export interface SessionSummary {
  hub_name: string
  status: 'active' | 'inactive' | string
  current_counter?: number
  stats?: Record<string, unknown>
}

// POST /api/sessions/restore -- used by the legacy
// restoreOrdersStateFromRedis(): rehydrates the backend's in-memory state
// from Redis AND returns everything the Orders tab needs to repaint
// itself after a refresh/re-login (stats, first history page, batch file).
export interface RestoredBatchFile {
  filename?: string
  orders?: string[]
  total_orders?: number
  current_index?: number
}
export interface SessionRestoreResponse {
  status: 'restored' | 'no_session' | string
  error?: string
  stats?: { sent?: number; accepted?: number; rejected?: number; executed?: number; pending?: number }
  orders?: {
    order_id: string
    message_type?: string
    raw_order_data?: string
    sent_at?: string
    status?: string
    responses?: { type: string; data: string; received_at?: string }[]
  }[]
  batch_file?: RestoredBatchFile | null
  session_info?: { status?: string; current_counter?: number | null }
}

export interface SessionListResponse {
  sessions: SessionSummary[]
}

// === Admin (User Management) ===

export interface AdminUser {
  id: number
  username: string
  role: UserRole
  is_active: boolean
  must_change_password: boolean
  /** an authenticator app is set up for this account */
  mfa_enabled?: boolean
  created_at: string | null
  last_login: string | null
}

export interface UserCreatePayload {
  username: string
  password: string
  role: UserRole
}

export interface UserUpdatePayload {
  username?: string
  role?: UserRole
  is_active?: boolean
  password?: string
}

// === Configuration: Hub configs ===

export interface HubConfig {
  id: number
  hub_name: string
  server_ip: string
  sender_port: number
  receiver_port: number
  sender_username: string
  receiver_username: string
  mode?: 'both' | 'sender' | 'receiver' | 'none'
  is_active: boolean
  created_at: string | null
  session_stale?: string[]
  profile?: string
  window_size?: number | null
  rate_limit?: number
  rate_burst?: number
  hub_rate_limit?: number
  rate_mode?: 'shape' | 'refuse'
  allow_fault_injection?: boolean
}

export interface HubConfigDetail {
  hub_name: string
  server_ip: string
  sender_port: number
  receiver_port: number
  sender_username: string
  receiver_username: string
  profile?: string
  window_size?: number | null
  rate_limit?: number
  rate_burst?: number
  hub_rate_limit?: number
  rate_mode?: 'shape' | 'refuse'
  allow_fault_injection?: boolean
}

export interface HubConfigPayload {
  hub_name: string
  original_hub_name: string | null
  server_ip: string
  sender_port: number
  receiver_port: number
  sender_username: string
  sender_password: string
  receiver_username: string
  receiver_password: string
  profile?: string
  window_size?: number | null
  rate_limit?: number
  rate_burst?: number
  hub_rate_limit?: number
  rate_mode?: 'shape' | 'refuse'
  allow_fault_injection?: boolean
}

export interface PortTestResult {
  port: number
  status: string
  detail: string
}

export interface HubTestConnectionResult {
  server_reachable: boolean
  sender_port: PortTestResult
  receiver_port: PortTestResult
}

// === Configuration: DB configs ===

export interface DbConfig {
  config_name: string
  db_name: string
  db_server_ip: string
  db_port: number
  db_sid: string | null
  db_username: string
  db_connect_type: 'auto' | 'service' | 'sid' | 'dsn'
  db_dsn: string | null
  db_auth_mode: 'default' | 'sysdba' | 'sysoper' | 'sysbackup' | 'sysdg' | 'syskm' | 'sysasm'
  db_client_mode: 'auto' | 'thin' | 'thick'
  db_protocol: 'tcp' | 'tcps'
  db_ssl_dn_match: boolean
  db_wallet_location: string | null
  db_connect_timeout: number
  is_active: boolean
  updated_at: string | null
}

export interface DbConfigListResponse {
  configs: DbConfig[]
}

export interface DbConfigPayload {
  config_name: string
  db_name: string
  db_server_ip: string
  db_port: number
  db_sid: string | null
  db_username: string
  db_connect_type: 'auto' | 'service' | 'sid' | 'dsn'
  db_dsn: string | null
  db_auth_mode: 'default' | 'sysdba' | 'sysoper' | 'sysbackup' | 'sysdg' | 'syskm' | 'sysasm'
  db_client_mode: 'auto' | 'thin' | 'thick'
  db_protocol: 'tcp' | 'tcps'
  db_ssl_dn_match: boolean
  db_wallet_location: string | null
  db_connect_timeout: number
  db_password: string
  original_config_name: string | null
}

export interface DbTestResponse {
  db: { status: string; detail: string; server_version?: string; driver_mode?: string; hint?: string }
}

export interface DbClientInfo {
  driver_mode: 'thick' | 'thin' | 'none'
  client_version: string
  reaches: string
  note: string
  preference: string
  oracledb_version: string
}

// === Configuration: hub sessions ===

export interface SessionCreateResponse {
  status: string
  session_id: string
  hub_name: string
}

export interface SessionEndResponse {
  final_stats?: { sent: number; accepted: number }
  error?: string
}

// === Configuration: system config (admin-only) ===

export interface SystemConfigRow {
  key: string
  value: string | null
  is_secret: boolean
  description: string | null
  applies?: string
  source?: string
}

export interface SystemConfigListResponse {
  config: SystemConfigRow[]
}

// === Market View ===

export interface MarketSummary {
  buy_count: number
  sell_count: number
  trade_count: number
  stop_order_count: number
  as_of: string
}

export interface OrderBookRow {
  price: number
  quantity: number | string
  client?: string | null
  rid?: string | null
  table?: string
}

export interface OrderRowColumn {
  name: string
  type?: string | null
  size?: number | null
  precision?: number | null
  scale?: number | null
  nullable?: boolean | null
  comment?: string | null
}

export interface OrderRowDetail {
  table: string
  rid: string
  found: boolean
  columns: OrderRowColumn[]
  values: unknown[]
  meta_source?: 'dictionary' | 'cursor'
}

export interface OrderBookData {
  buy_orders: OrderBookRow[]
  sell_orders: OrderBookRow[]
  buy_stop_orders?: OrderBookRow[]
  sell_stop_orders?: OrderBookRow[]
  last_price: number | null
  has_client_column?: boolean
  as_of: string
}

export interface InstrumentSuggestion {
  isin: string
}

export interface InstrumentSearchResponse {
  instruments: (string | InstrumentSuggestion)[]
}

// === Generate Orders ===

export interface GenInstrument {
  isin: string
  min_price: number | null
  max_price: number | null
  max_qty_buy: number | string | null      // a string when above 2**53 (kept exact)
  max_qty_sell: number | string | null
}

export interface GenInstrumentPoolResponse {
  instruments: GenInstrument[]
}

export interface GenPosition {
  cisin: string
  account: string
  broker: string
  short_sell_pos?: string | number
  ownership_pos?: string | number
}

/** Compact position row: [cisin, account, broker, short_sell_pos, ownership_pos]. */
/** (quantities are strings: Oracle NUMBER can exceed 2**53, which a JSON number cannot hold exactly) */
export type GenPositionRow = [string, string, string, string, string]

export interface GenPositionsQueryResponse {
  positions?: GenPosition[]
  rows?: GenPositionRow[]
  count?: number
  capped?: boolean
  total_matching: number | null
}

export interface GenPositionsSearchResponse {
  positions: GenPosition[]
}

// === Orders (message structure, parse/build, send, bulk, history) ===

export interface MessageFieldDef {
  name: string
  offset: number
  length: number
  type: 'alphanumeric' | 'numeric'
  description: string
  is_aggregate: boolean
  max_occurrences: number
  aggregate_fields: MessageFieldDef[] | null
}

export interface MessageStructureResponse {
  message_type: string
  size_info: unknown
  fields: MessageFieldDef[]
}

export interface ParseMessageResponse {
  message_type: string
  fields: Record<string, string>
}

export interface BuildMessageResponse {
  message_type: string
  raw_message: string
  length: number
}

export interface SendOrderResponse {
  msg_id: string
  status?: string
}

export interface SendBulkStartResponse {
  job_id: string
  status?: string
}

export interface BulkSendCompleteMsg {
  type: 'bulk_send_complete'
  job_id: string
  sent: number
  failed: number
  total: number
  status: 'done' | 'completed' | 'cancelled' | 'error'
}

export interface BulkSendProgressMsg {
  type: 'bulk_send_progress'
  job_id: string
  sent: number
  failed: number
  total: number
  // Added with the progress-bar work (older backends omit them):
  prepared?: number
  phase?: 'preparing' | 'sending' | 'done'
  elapsed_ms?: number
}

export interface ActiveBulkJobResponse {
  active: boolean
  job_id?: string
  sent?: number
  failed?: number
  total?: number
  status?: string
}

export interface OrderStatistics {
  sent: number
  accepted: number
  rejected: number
  executed: number
  pending: number
}

export interface OrderHistoryEntry {
  order_id: string
  raw_message: string
  timestamp?: string
  responses?: { message_type: string; raw_response: string; timestamp?: string }[]
}

export interface OrderHistoryResponse {
  orders: OrderHistoryEntry[]
  limit: number
  offset: number
}

export interface SessionInfo {
  status: string
  counter?: number | null
  current_counter?: number | null
  stats?: { sent: number; accepted: number }
}

export interface OrderResponseWsMsg {
  type: 'order_response'
  msg_id: string
  message_type: string
  response: string
  timestamp?: string
}

export interface GenDistributionMeta {
  params: string[]
  tooltip: string[]
}

export interface GenDistributionsResponse {
  distributions: Record<string, GenDistributionMeta>
}

export type GenOrderSide = 'buy' | 'sell' | 'cross' | 'mixed'

export interface GenValueSpec {
  mode: 'manual' | 'distribution'
  value?: number
  distribution?: string
  params?: number[]
  min_clamp?: number
  max_clamp?: number
}

export interface GenerateOrdersSpec {
  order_mode: GenOrderSide
  count: number
  instrument: string
  datetime: string
  broker: null
  name_prefix: string
  price: GenValueSpec
  quantity: GenValueSpec
  stop_price: GenValueSpec
  price_decimals: number | null
  price_qtick: number
  stop_price_decimals: number | null
  stop_price_qtick: number
  filename: string
  positions_pool?: GenPosition[]
  accounts_pool: string[]
  field_overrides: Record<string, string>
}
