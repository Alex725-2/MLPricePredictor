import { Fragment } from 'react'

const inlinePattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\))/g
const listPattern = /^\s*([-*+]|\d+\.)\s+(.+)$/
const tableDivider = /^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$/

function cells(line: string) {
  return line.trim().replace(/^\||\|$/g, '').split('|').map(cell => cell.trim())
}

function inline(text: string) {
  return text.split(inlinePattern).map((part, index) => {
    if (index % 2 === 0) return part
    if (part.startsWith('`')) return <code key={index}>{part.slice(1, -1)}</code>
    if (part.startsWith('**') || part.startsWith('__')) return <strong key={index}>{part.slice(2, -2)}</strong>
    if (part.startsWith('*')) return <em key={index}>{part.slice(1, -1)}</em>
    const boundary = part.indexOf('](')
    return <a key={index} href={part.slice(boundary + 2, -1)}>{part.slice(1, boundary)}</a>
  })
}

export function AgentMarkdown({ text }: { text: string }) {
  const lines = text.split(/\r?\n/)
  const blocks = []
  for (let index = 0; index < lines.length;) {
    const line = lines[index++]
    if (!line.trim()) continue
    if (line.startsWith('```')) {
      const code = []
      while (index < lines.length && !/^\s*```\s*$/.test(lines[index])) code.push(lines[index++])
      index++
      blocks.push(<pre key={index}><code>{code.join('\n')}</code></pre>)
      continue
    }
    const heading = /^(#{1,6})\s+(.+)$/.exec(line)
    if (heading) {
      const Heading = heading[1].length === 1 ? 'h3' : heading[1].length === 2 ? 'h4' : 'h5'
      blocks.push(<Heading key={index}>{inline(heading[2])}</Heading>)
      continue
    }
    if (line.includes('|') && tableDivider.test(lines[index] ?? '')) {
      const headers = cells(line)
      const rows = []
      index++
      while (index < lines.length && lines[index].includes('|')) rows.push(cells(lines[index++]))
      blocks.push(<div key={index} className="mcp-table"><table>
        <thead><tr>{headers.map((value, column) => <th key={column} scope="col">{inline(value)}</th>)}</tr></thead>
        <tbody>{rows.map((row, position) => <tr key={position}>{headers.map((_, column) =>
          <td key={column}>{inline(row[column] ?? '')}</td>)}</tr>)}</tbody>
      </table></div>)
      continue
    }
    const item = listPattern.exec(line)
    if (item) {
      const ordered = item[1].endsWith('.')
      const items = [item[2]]
      for (let next = listPattern.exec(lines[index] ?? ''); next && next[1].endsWith('.') === ordered;
        next = listPattern.exec(lines[++index] ?? '')) items.push(next[2])
      const children = items.map((value, position) => <li key={position}>{inline(value)}</li>)
      blocks.push(ordered ? <ol key={index} start={Number.parseInt(item[1], 10)}>{children}</ol> : <ul key={index}>{children}</ul>)
      continue
    }
    const paragraph = [line]
    while (index < lines.length && lines[index].trim() && !/^(?:```|#{1,6}\s)/.test(lines[index])
      && !listPattern.test(lines[index])) paragraph.push(lines[index++])
    blocks.push(<p key={index}>{paragraph.map((value, position) => <Fragment key={position}>
      {position > 0 && '\n'}{inline(value)}
    </Fragment>)}</p>)
  }
  return <div className="mcp-markdown">{blocks}</div>
}
