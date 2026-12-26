// Read-only mapping for an already observed Windows DSH accessibility tree.
// Does not activate the window, send keystrokes or read the application database.
import { createHmac, randomBytes } from 'node:crypto'

export function dshObserver() {
  const key = randomBytes(32)
  function tag(label, value) {
    return createHmac('sha256', key).update(label + '\0' + value).digest('hex')
  }
  return function observe(tree, phase, pid) {
    const rows = tree.split('\n').map(s => s.trim().replace(/^\d+\s+/, ''))
    const one = pattern => {
      const found = rows.filter(s => pattern.test(s))
      if (found.length !== 1) throw Error('missing or ambiguous UI marker: ' + pattern.source)
      return found[0].match(pattern)[1]
    }
    const id = one(/^button \(按钮\) 会话面板 ID: dsh-session-panel-toggle-(\S+)$/)
    const result = { phase, pid, thread: tag('thread', id) }
    if (phase === 'away') return result
    const title = one(/^document \(文档\) (.+) — DeepSeek Harness(?: Value: dsh-app:\/\/app\/.*)?$/)
    const turns = Number(one(/^button \(按钮\) (\d+) 轮 \d+ 步/))
    const end = rows.lastIndexOf('button (按钮) 复制')
    const start = rows.lastIndexOf('text (文本) 已完成', end)
    if (start < 0 || end <= start || !rows.slice(end + 1, end + 6).some(s => s.includes('好的回答'))) {
      throw Error('final assistant boundary unavailable')
    }
    const body = rows.slice(start+1, end).filter(s => s.startsWith('text (文本) ')).join('\n')
    if (!body) throw Error('no visible assistant text')
    return {
      ...result, turns, last:tag('reply', body),
      input_editable: rows.some(s => /^text field \(编辑\) \(settable, string\) 发消息或创建任务/.test(s)),
      sidebar_present: rows.some(s => s.startsWith('tree item (树项目) (selectable) ' + title + ' ')),
      no_errors: !rows.some(s => /^(?:alert|text) \([^)]+\) (?:工具注册失败|历史加载失败|会话加载失败|插件加载失败)/.test(s))
    }
  }
}
