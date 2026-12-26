// Types of the platform endpoints the shell calls. A product keeps its own types next to its feature.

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


export interface SystemConfigRow {
  key: string
  value: string | null
  default?: string
  is_secret: boolean
  label?: string
  group?: string
  kind?: 'int' | 'choice' | 'text' | 'secret'
  unit?: string | null
  min?: number | null
  max?: number | null
  choices?: [string, string][] | null
  description: string | null
  applies?: string
  source?: string
  updated_at?: string | null
  updated_by?: string | null
}

export interface SystemConfigListResponse {
  config: SystemConfigRow[]
}


