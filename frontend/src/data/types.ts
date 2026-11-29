/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
  /** 待处理卡片统计的状态，默认取 statuses[1]；迁移类模块的待处理状态位置不同需显式指定。 */
  pendingStatus?: string
  /** 已完成卡片统计的状态，默认取最后一个状态；迁移类模块单独指定。 */
  confirmedStatus?: string
  /** 只能通过专用接口登记的模块（如迁移回填、标签凭据），工作台隐藏通用登记按钮。 */
  createDisabled?: boolean
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
