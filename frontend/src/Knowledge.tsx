import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Download, FileText, LockKeyhole, RefreshCw, Trash2, Upload } from 'lucide-react'
import { useLoad } from './api'
import { Empty, Notice, Panel, Table, fmt } from './ui'
import { RagError, isRagId, maxDocumentBytes, originalUrl, ragApi, type AcceptedJob, type Job, type RagDocument } from './ragApi'
import './rag.css'

const documentStatuses: Record<RagDocument['status'], string> = {
  ready: 'Опубликован', queued: 'В очереди', indexing: 'Индексируется', failed: 'Ошибка индексации',
}
const jobStatuses: Record<Job['status'] | 'unavailable', string> = {
  queued: 'В очереди', running: 'Выполняется', succeeded: 'Завершено', failed: 'Ошибка', unavailable: 'Недоступно',
}
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Операцию выполнить не удалось.'
const documentLink = (id: string) => '?document=' + encodeURIComponent(id)

type TrackedJob = {
  id: string
  title: string
  action: 'Загрузка и индексация' | 'Переиндексация' | 'Удаление'
  status: Job['status'] | 'unavailable'
  error?: string
}

async function loadDocuments(managed: boolean, signal: AbortSignal) {
  const documents = new Map<string, RagDocument>()
  let offset = 0
  while (true) {
    const page = await ragApi.documents(offset, managed, signal)
    for (const document of page.items) documents.set(document.document_id, document)
    offset += page.items.length
    if (!page.items.length || offset >= page.total) break
  }
  return [...documents.values()]
}

function DocumentPreview({ id, title }: { id: string; title: string }) {
  const preview = useLoad('preview:' + id, signal => ragApi.preview(id, signal))
  return <>
    <a className="jump rag-download" href={originalUrl(id)} download><Download />Скачать оригинал</a>
    {!preview.data ? <Notice {...preview} /> : <>
      <pre className="rag-excerpt rag-document-text" aria-label={'Текст документа ' + title} tabIndex={0}>{preview.data.text}</pre>
      {preview.data.truncated && <p className="rag-hint">Показана часть текста. Полный документ доступен для скачивания.</p>}
    </>}
  </>
}

function DocumentDetail({ id, managed, revision }: { id: string; managed: boolean; revision: number }) {
  const query = useLoad('document:' + id + ':' + managed + ':' + revision, signal => ragApi.document(id, managed, signal))
  const document = query.data
  return <Panel title={document?.title ?? 'Документ'} action={<Link className="jump" to="/knowledge">К списку</Link>}>
    {!document ? <Notice {...query} /> : <>
      <p>{documentStatuses[document.status]} · Чанков {fmt(document.active_chunk_count)} · {fmt(document.size_bytes / 1024, 1)} КиБ</p>
      {document.active_chunk_count > 0
        ? <DocumentPreview id={id} title={document.title} />
        : <Empty>Оригинал и текст станут доступны после публикации.</Empty>}
    </>}
  </Panel>
}

export function KnowledgeBase() {
  const [params, setParams] = useSearchParams()
  const id = params.get('document')
  const [search, setSearch] = useState('')
  const [open, setOpen] = useState(false)
  const [token, setToken] = useState('')
  const [revision, setRevision] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirmation, setConfirmation] = useState<string>()
  const [jobs, setJobs] = useState<TrackedJob[]>([])
  const request = useRef<AbortController | null>(null)
  const managed = open && !!token
  const query = useLoad('documents:' + managed + ':' + revision, signal => loadDocuments(managed, signal))
  const pending = jobs.filter(job => job.status === 'queued' || job.status === 'running').map(job => job.id).join(',')

  useEffect(() => () => request.current?.abort(), [])
  useEffect(() => {
    if (!managed || !pending) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      for (const jobId of pending.split(',')) {
        try {
          const result = await ragApi.job(jobId, controller.signal)
          if (controller.signal.aborted) return
          if (result.status === 'succeeded' || result.status === 'failed') setRevision(previous => previous + 1)
          setJobs(previous => previous.map(job => job.id === jobId
            ? { ...job, status: result.status, error: result.status === 'failed' ? 'Проверьте документ или запустите переиндексацию.' : undefined }
            : job))
        } catch (failure) {
          if (controller.signal.aborted) return
          let reason = failure
          if (failure instanceof RagError && failure.status === 404) {
            try {
              await ragApi.session(controller.signal)
              if (controller.signal.aborted) return
              setJobs(previous => previous.map(job => job.id === jobId
                ? { ...job, status: 'unavailable', error: 'Сервер больше не возвращает статус задания.' } : job))
              continue
            } catch (sessionFailure) {
              if (controller.signal.aborted) return
              reason = sessionFailure
            }
          }
          if (reason instanceof RagError && (reason.status === 401 || reason.status === 403)) {
            setToken('')
            setError('Сессия истекла. Войдите снова, чтобы продолжить просмотр заданий.')
            return
          }
          setJobs(previous => previous.map(job => job.id === jobId ? { ...job, error: errorText(reason) } : job))
        }
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 3500)
    }
    timer = setTimeout(poll, 1200)
    return () => { controller.abort(); clearTimeout(timer) }
  }, [managed, pending])

  async function perform<T>(task: (signal: AbortSignal) => Promise<T>, apply: (result: T) => void, silentUnauthorized = false) {
    if (request.current) return
    const controller = new AbortController()
    request.current = controller
    setBusy(true)
    setError('')
    try {
      const result = await task(controller.signal)
      if (!controller.signal.aborted) apply(result)
    } catch (failure) {
      if (controller.signal.aborted) return
      if (failure instanceof RagError && (failure.status === 401 || failure.status === 403)) {
        setToken('')
        if (silentUnauthorized && failure.status === 401) return
      }
      setError(errorText(failure))
    } finally {
      if (request.current === controller) {
        request.current = null
        if (!controller.signal.aborted) setBusy(false)
      }
    }
  }

  function toggleManagement() {
    if (open) {
      request.current?.abort()
      request.current = null
      setBusy(false)
      setOpen(false)
      setToken('')
      setError('')
      setConfirmation(undefined)
    } else {
      setOpen(true)
      void perform(ragApi.session, session => setToken(session.csrf_token), true)
    }
  }

  function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const password = new FormData(event.currentTarget).get('password')
    event.currentTarget.reset()
    if (typeof password === 'string' && password) void perform(signal => ragApi.login(password, signal), setToken)
  }

  function track(job: AcceptedJob, action: TrackedJob['action'], title: string) {
    setJobs(previous => [{ id: job.job_id, status: 'queued', action, title }, ...previous])
    setRevision(previous => previous + 1)
  }

  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!managed) return
    const form = event.currentTarget
    const file = (form.elements.namedItem('file') as HTMLInputElement).files?.[0]
    if (!file) return
    if (file.size === 0 || file.size > maxDocumentBytes) {
      setError('Выберите непустой файл размером до 5 МиБ.')
      return
    }
    if (!/\.(?:txt|md|markdown|pdf)$/i.test(file.name)) {
      setError('Допустимы TXT, Markdown и PDF с текстовым слоем.')
      return
    }
    void perform(signal => ragApi.upload(file, token, signal), job => {
      form.reset()
      track(job, 'Загрузка и индексация', file.name)
    })
  }

  function mutate(document: RagDocument, remove: boolean) {
    if (!managed) return
    setConfirmation(undefined)
    void perform(signal => remove
      ? ragApi.remove(document.document_id, token, signal)
      : ragApi.reindex(document.document_id, token, signal), job => {
      if (remove && id === document.document_id) setParams({})
      track(job, remove ? 'Удаление' : 'Переиндексация', document.title)
    })
  }

  const filtered = query.data?.filter(document => document.title.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))
  const rows = filtered?.map(document => {
    const deleting = confirmation === document.document_id
    return [
      <Link className="jump rag-file-link" to={documentLink(document.document_id)} key="title"><FileText />{document.title}</Link>,
      documentStatuses[document.status],
      fmt(document.active_chunk_count),
      ...(managed ? [<div className="actions rag-document-actions" key="actions">
        {deleting ? <>
          <span>Удалить документ?</span>
          <button type="button" disabled={busy} onClick={() => mutate(document, true)}>Подтвердить удаление</button>
          <button type="button" onClick={() => setConfirmation(undefined)}>Отмена</button>
        </> : <>
          <button type="button" aria-label={'Переиндексировать ' + document.title}
            disabled={busy || document.status === 'queued' || document.status === 'indexing'}
            onClick={() => mutate(document, false)}><RefreshCw />Переиндексировать</button>
          <button type="button" aria-label={'Удалить ' + document.title} disabled={busy}
            onClick={() => setConfirmation(document.document_id)}><Trash2 />Удалить</button>
        </>}
      </div>] : []),
    ]
  })

  return <>
    <Panel title={managed ? 'Все документы' : 'Опубликованные документы'} action={
      <button type="button" aria-expanded={open} aria-controls="document-management" onClick={toggleManagement}>
        <LockKeyhole />{open ? 'Свернуть управление' : 'Управление документами'}
      </button>
    }>
      <p className="subtitle">Вымышленные демонстрационные материалы дилерского центра «Северная трасса».</p>
      {!query.data ? <Notice {...query} /> : <>
        <label className="rag-document-search">Поиск по названию
          <input type="search" value={search} onChange={event => setSearch(event.target.value)} />
        </label>
        {rows?.length ? <Table head={['Документ', 'Статус', 'Чанки', ...(managed ? ['Действия'] : [])]} rows={rows} />
          : <Empty>{search.trim() ? 'По этому названию ничего не найдено' : 'В списке пока нет документов'}</Empty>}
      </>}
    </Panel>
    <div id="document-management" hidden={!open}>
      {open && <Panel title="Управление документами" action={managed && <button type="button" disabled={busy}
        onClick={() => void perform(signal => ragApi.logout(token, signal), () => { setToken(''); setConfirmation(undefined) })}>Выйти</button>}>
        {error && <Notice error={error} />}
        {managed ? <>
          <form className="rag-form" onSubmit={upload}>
            <label>Файл
              <input type="file" name="file" accept=".txt,.md,.markdown,.pdf" disabled={busy} required />
            </label>
            <p className="rag-hint">TXT и Markdown в UTF-8, PDF с текстовым слоем. До 5 МиБ. После индексации текст и оригинал станут общедоступны.</p>
            <button type="submit" className="primary" disabled={busy}><Upload />Загрузить и индексировать</button>
          </form>
          {jobs.length > 0 && <div className="rag-jobs" aria-live="polite">
            <h3>Задания текущей страницы</h3>
            <ul>{jobs.map(job => <li key={job.id}><strong>{job.title}</strong>
              <span>{job.action} · {jobStatuses[job.status]}</span>{job.error && <small>{job.error}</small>}</li>)}</ul>
          </div>}
        </> : <form className="rag-form" onSubmit={login}>
          <p className="subtitle">Хотите не только задавать вопросы, но и управлять базой знаний? Пригласите меня на собеседование — продемонстрирую весь процесс!</p>
          <label>Административный пароль
            <input type="password" name="password" autoComplete="current-password" required disabled={busy} />
          </label>
          <button type="submit" className="primary" disabled={busy}>Войти</button>
        </form>}
        {busy && <p role="status" className="rag-hint">Операция выполняется…</p>}
      </Panel>}
    </div>
    {id && (isRagId(id) ? <DocumentDetail key={id} id={id} managed={managed} revision={revision} />
      : <Notice error="Ссылка на документ некорректна." />)}
  </>
}
