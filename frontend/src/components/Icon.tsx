import type { CSSProperties } from 'react'
import {
  AppstoreOutlined,
  AuditOutlined,
  BellOutlined,
  CheckOutlined,
  ClockCircleOutlined,
  CloseOutlined,
  DatabaseOutlined,
  DeleteOutlined,
  DesktopOutlined,
  DisconnectOutlined,
  DownOutlined,
  EditOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
  ExportOutlined,
  FilterOutlined,
  LeftOutlined,
  LineChartOutlined,
  LockOutlined,
  MenuOutlined,
  PlusOutlined,
  ReloadOutlined,
  RightOutlined,
  SafetyCertificateFilled,
  SafetyCertificateOutlined,
  SearchOutlined,
  SettingOutlined,
  SlidersOutlined,
  SwapOutlined,
  TeamOutlined,
  ThunderboltOutlined,
  UserOutlined,
  WarningOutlined,
} from '@ant-design/icons'

export type IconName =
  | 'overview' | 'hosts' | 'traffic' | 'skills' | 'audit' | 'rules'
  | 'plus' | 'refresh' | 'search' | 'check' | 'close' | 'warning'
  | 'shield' | 'pulse' | 'chevron-right' | 'chevron-down' | 'external'
  | 'disconnect' | 'edit' | 'trash' | 'filter' | 'clock' | 'database'
  | 'bolt' | 'lock' | 'menu' | 'settings' | 'groups' | 'bell' | 'user' | 'left'
  | 'eye' | 'eye-off'

type AntIcon = typeof AppstoreOutlined

const ICONS: Record<IconName, AntIcon> = {
  overview: AppstoreOutlined,
  hosts: DesktopOutlined,
  traffic: SwapOutlined,
  skills: SafetyCertificateOutlined,
  audit: AuditOutlined,
  rules: SlidersOutlined,
  plus: PlusOutlined,
  refresh: ReloadOutlined,
  search: SearchOutlined,
  check: CheckOutlined,
  close: CloseOutlined,
  warning: WarningOutlined,
  shield: SafetyCertificateFilled,
  pulse: LineChartOutlined,
  'chevron-right': RightOutlined,
  'chevron-down': DownOutlined,
  external: ExportOutlined,
  disconnect: DisconnectOutlined,
  edit: EditOutlined,
  trash: DeleteOutlined,
  filter: FilterOutlined,
  clock: ClockCircleOutlined,
  database: DatabaseOutlined,
  bolt: ThunderboltOutlined,
  lock: LockOutlined,
  menu: MenuOutlined,
  settings: SettingOutlined,
  groups: TeamOutlined,
  bell: BellOutlined,
  user: UserOutlined,
  left: LeftOutlined,
  eye: EyeOutlined,
  'eye-off': EyeInvisibleOutlined,
}

interface IconProps {
  name: IconName
  size?: number
  className?: string
  style?: CSSProperties
}

export default function Icon({ name, size = 18, className, style }: IconProps) {
  const Glyph = ICONS[name]
  return <Glyph aria-hidden className={className} style={{ fontSize: size, ...style }} />
}
