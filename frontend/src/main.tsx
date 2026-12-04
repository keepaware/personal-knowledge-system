import { useEffect, useState, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Archive,
  ArrowDownToLine,
  ArrowLeft,
  ArrowUpRight,
  BookOpen,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Database,
  FileText,
  Folder,
  FolderInput,
  HardDrive,
  Image as ImageIcon,
  Layers3,
  LoaderCircle,
  LockKeyhole,
  Plus,
  RotateCcw,
  Search,
  Upload,
  Video,
  X,
} from 'lucide-react';
import {
  api,
  assetPath,
  batchLabels,
  completenessLabels,
  formatDate,
  kindLabels,
  message,
  safeUrl,
  type Album,
  type Asset,
  type Batch,
  type Note,
  type Page,
  type Stats,
} from './api';
import './styles.css';

const navigation = [
  { route: '/library', label: '原始收藏库', icon: BookOpen },
  { route: '/imports', label: '导入与批次', icon: FolderInput },
  { route: '/backup', label: '备份与恢复', icon: HardDrive },
];

function useRoute() {
  const [path, setPath] = useState(() => location.hash.slice(1) || '/library');
  useEffect(() => {
    function onChange() {
      setPath(location.hash.slice(1) || '/library');
      window.scrollTo({ top: 0 });
    }
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);
  return path;
}

function useRequest<T>(path: string, revision: number) {
  const [result, setResult] = useState<{ path: string; revision: number; data?: T; error?: string }>();
  useEffect(() => {
    const controller = new AbortController();
    api<T>(path, { signal: controller.signal })
      .then((data) => setResult({ path, revision, data }))
      .catch((error) => {
        if (!controller.signal.aborted) setResult({ path, revision, error: message(error) });
      });
    return () => controller.abort();
  }, [path, revision]);
  return result?.path === path && result.revision === revision ? result : undefined;
}

function App() {
  const route = useRoute();
  const current = navigation.find((item) => route.startsWith(item.route)) ?? navigation[0];
  const [revision, setRevision] = useState(0);
  const [toast, setToast] = useState('');
  const refresh = () => setRevision((previous) => previous + 1);
  const noteMatch = route.match(/^\/library\/(\d+)$/);
  const stats = useRequest<Stats>('/stats', revision)?.data;

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(''), 4800);
    return () => window.clearTimeout(timer);
  }, [toast]);

  return (
    <div className="shell">
      <aside className="sidebar">
        <a href="#/library" className="brand" aria-label="个人知识库首页">
          <span className="brand-mark"><Layers3 size={23} strokeWidth={1.7} /></span>
          <strong>个人知识库</strong>
        </a>
        <nav aria-label="主导航" className="nav">
          {navigation.map(({ route: href, label, icon: Icon }) => (
            <a href={`#${href}`} key={href} aria-current={current.route === href ? 'page' : undefined}>
              <Icon size={19} strokeWidth={1.65} /> <span>{label}</span>
            </a>
          ))}
        </nav>
        <div className="sidebar-footer">
          <div className="local-icon"><LockKeyhole size={16} strokeWidth={1.7} /></div>
          <div><strong>本地归档</strong><small>原始资料保存在数据目录</small></div>
        </div>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <span className="workspace-label"><Archive size={16} /> 归档工作台</span>
          <span className="local-status"><span /> 本地模式</span>
        </header>
        <main className="content" id="main">
          {noteMatch ? (
            <NoteDetail id={noteMatch[1]} revision={revision} onRetry={refresh} />
          ) : current.route === '/imports' ? (
            <Imports revision={revision} onChange={refresh} onToast={setToast} />
          ) : current.route === '/backup' ? (
            <Backup />
          ) : (
            <Library revision={revision} stats={stats} onChange={refresh} onToast={setToast} />
          )}
        </main>
      </div>
      {toast && <div className="toast" role="status"><CheckCircle2 size={18} />{toast}<button type="button" onClick={() => setToast('')} aria-label="关闭提示"><X size={16} /></button></div>}
    </div>
  );
}

function Heading({ title, description, children }: { title: string; description: string; children?: ReactNode }) {
  return <div className="heading"><div><h1>{title}</h1><p>{description}</p></div>{children && <div className="heading-action">{children}</div>}</div>;
}

function ErrorCard({ error, onRetry }: { error?: string; onRetry?: () => void }) {
  if (!error) return null;
  return (
    <div className="alert" role="alert">
      <CircleAlert size={18} /><span>{error}</span>
      {onRetry && <button type="button" className="text-button" onClick={onRetry}>重试</button>}
    </div>
  );
}

function Loading() {
  return <div className="loading" role="status"><LoaderCircle size={20} className="spin" /> 正在读取数据…</div>;
}

function Library({ revision, stats, onChange, onToast }: {
  revision: number;
  stats?: Stats;
  onChange: () => void;
  onToast: (message: string) => void;
}) {
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [album, setAlbum] = useState('');
  const [kind, setKind] = useState('');
  const [status, setStatus] = useState('');
  const [batch, setBatch] = useState('');
  const [page, setPage] = useState(1);
  const [demoBusy, setDemoBusy] = useState(false);
  const [error, setError] = useState('');
  const isFiltered = !!(query || album || kind || status || batch);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery(search.trim());
      setPage(1);
    }, 260);
    return () => window.clearTimeout(timer);
  }, [search]);

  const filter = new URLSearchParams({ page: String(page), limit: '24' });
  if (query) filter.set('q', query);
  if (album) filter.set('album', album);
  if (kind) filter.set('kind', kind);
  if (status) filter.set('status', status);
  if (batch) filter.set('batch', batch);

  const notes = useRequest<Page<Note>>(`/notes?${filter}`, revision);
  const albums = useRequest<Album[]>('/albums', revision)?.data ?? [];
  const batches = useRequest<Batch[]>('/batches', revision)?.data ?? [];
  const visibleNotes = notes?.data;
  const pages = visibleNotes ? Math.max(1, Math.ceil(visibleNotes.total / visibleNotes.limit)) : 1;

  function clearFilters() {
    setSearch('');
    setQuery('');
    setAlbum('');
    setKind('');
    setStatus('');
    setBatch('');
    setPage(1);
  }

  async function loadDemo() {
    setError('');
    setDemoBusy(true);
    try {
      const imported = await api<Batch>('/demo', { method: 'POST' });
      if (imported.status !== 'complete') {
        setError(imported.error || '演示数据未全部导入，请到导入与批次查看结果。');
      } else {
        onToast('演示数据已载入');
      }
      clearFilters();
      onChange();
    } catch (failure) {
      setError(message(failure));
    } finally {
      setDemoBusy(false);
    }
  }

  function changeFilter(setter: (value: string) => void, value: string) {
    setter(value);
    setPage(1);
  }

  return (
    <>
      <Heading title="原始收藏库" description="查找已归档的笔记，并核对原文、附件和来源。">
        <a className="button primary" href="#/imports"><Plus size={18} /> 导入文件</a>
      </Heading>
      <div className="summary">
        <Metric icon={BookOpen} label="原始笔记" amount={stats?.notes} />
        <Metric icon={Folder} label="原始专辑" amount={stats?.albums} />
        <Metric icon={CheckCircle2} label="完整保存" amount={stats?.complete} />
        <Metric icon={CircleAlert} label="部分保存或无法获取" amount={stats ? stats.partial + stats.unavailable : undefined} />
      </div>
      <section className="library" aria-label="笔记列表">
        <div className="section-head">
          <div className="section-title"><h2>全部笔记</h2>{visibleNotes && <span>{visibleNotes.total.toLocaleString()} 篇</span>}</div>
        </div>
        <div className="filter-panel">
          <label className="search"><Search size={19} /><input type="search" maxLength={250} value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索标题、正文或作者" aria-label="搜索标题、正文或作者" /></label>
          <div className="filters">
            <select value={album} onChange={(event) => changeFilter(setAlbum, event.target.value)} aria-label="原始专辑">
              <option value="">全部专辑</option>
              <option value="unfiled">未归档</option>
              <option value="unknown">专辑归属未知</option>
              {albums.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              <option value="unfiled">未归档</option>
              <option value="unknown">归属未知</option>
            </select>
            <select value={kind} onChange={(event) => changeFilter(setKind, event.target.value)} aria-label="内容类型">
              <option value="">全部类型</option>
              {Object.entries(kindLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
            </select>
            <select value={status} onChange={(event) => changeFilter(setStatus, event.target.value)} aria-label="保存状态">
              <option value="">保存状态</option>
              {Object.entries(completenessLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
            </select>
            <select value={batch} onChange={(event) => changeFilter(setBatch, event.target.value)} aria-label="导入批次">
              <option value="">全部批次</option>
              {batches.map((item) => <option key={item.id} value={item.id}>#{item.id} {item.filename}</option>)}
            </select>
          </div>
        </div>
        <ErrorCard error={error || notes?.error} onRetry={notes?.error ? onChange : undefined} />
        {!notes && <Loading />}
        {visibleNotes?.items.length ? (
          <div className="note-list">
            {visibleNotes.items.map((note) => <NoteRow note={note} key={note.id} />)}
          </div>
        ) : visibleNotes ? (
          <div className="empty">
            <div className="empty-art" aria-hidden="true"><FileText size={26} strokeWidth={1.55} /></div>
            <h3>{isFiltered ? '没有匹配的笔记' : '收藏库还没有笔记'}</h3>
            <p>{isFiltered ? '试试其他关键词，或清除筛选。' : '导入你的收藏文件，或载入演示数据体验整理流程。'}</p>
            {isFiltered ? (
              <button className="button secondary" type="button" onClick={clearFilters}>清除筛选</button>
            ) : (
              <button className="button secondary" type="button" disabled={demoBusy} onClick={loadDemo}>
                {demoBusy ? <LoaderCircle size={16} className="spin" /> : <FileText size={16} />}
                {demoBusy ? '正在载入…' : '载入演示数据'}
              </button>
            )}
          </div>
        ) : null}
        {visibleNotes && pages > 1 && (
          <div className="pagination">
            <button type="button" className="icon-button" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="上一页"><ChevronLeft size={19} /></button>
            <span>第 {page} / {pages} 页</span>
            <button type="button" className="icon-button" disabled={page >= pages} onClick={() => setPage(page + 1)} aria-label="下一页"><ChevronRight size={19} /></button>
          </div>
        )}
      </section>
    </>
  );
}

function Metric({ icon: Icon, label, amount }: { icon: typeof BookOpen; label: string; amount?: number }) {
  return <div className="metric"><span className="metric-icon"><Icon size={17} strokeWidth={1.75} /></span><div><strong>{amount?.toLocaleString() ?? '—'}</strong><span>{label}</span></div></div>;
}

function NoteRow({ note }: { note: Note }) {
  const cover = note.cover_asset && assetPath(note.cover_asset);
  const Icon = note.kind === 'video' ? Video : note.kind === 'image' ? ImageIcon : FileText;
  const albums = note.albums.map((item) => item.name);
  return (
    <a className="note-row" href={`#/library/${note.id}`}>
      <div className="thumbnail">{cover ? <img src={cover} alt="" loading="lazy" /> : <Icon size={23} strokeWidth={1.6} />}</div>
      <div className="note-row-copy">
        <h3>{note.title || '无标题笔记'}</h3>
        {note.body && <p>{note.body}</p>}
        <div className="note-meta"><span>{note.author || '作者未知'}</span><span>{kindLabels[note.kind] || '其他'}</span>{albums.length > 0 && <span>{albums.join('、')}</span>}</div>
      </div>
      <div className="note-row-end"><Status value={note.status} /><ChevronRight size={17} /></div>
    </a>
  );
}

function Status({ value, batch }: { value: string; batch?: boolean }) {
  const label = batch ? batchLabels[value] : completenessLabels[value as keyof typeof completenessLabels];
  return <span className={`status status-${value}`}><span />{label || value}</span>;
}

function NoteDetail({ id, revision, onRetry }: { id: string; revision: number; onRetry: () => void }) {
  const response = useRequest<Note>(`/notes/${id}`, revision);
  const note = response?.data;
  const originalLink = safeUrl(note?.source_url);
  const transcript = typeof note?.metadata?.transcript === 'string' ? note.metadata.transcript : null;

  return (
    <>
      <a className="back-link" href="#/library"><ArrowLeft size={16} /> 返回收藏库</a>
      {!response && <Loading />}
      <ErrorCard error={response?.error} onRetry={onRetry} />
      {note && <>
        <Heading title={note.title || '无标题笔记'} description={[note.author || '作者未知', kindLabels[note.kind] || '其他', formatDate(note.created_at)].join(' · ')}>
          {originalLink && <a className="button secondary" href={originalLink} target="_blank" rel="noreferrer">打开原始链接 <ArrowUpRight size={16} /></a>}
        </Heading>
        <div className="detail-layout">
          <div className="detail-main">
            <section className="panel detail-panel">
              <h2>原始正文</h2>
              {note.body ? <div className="body-text">{note.body}</div> : <p className="muted">没有已保存的正文。</p>}
            </section>
            {note.assets.length > 0 && <section className="panel detail-panel">
              <h2>附件</h2>
              <div className="media-list">{note.assets.map((asset, index) => <Media asset={asset} key={`${asset.sha256}-${index}`} />)}</div>
            </section>}
            {transcript && <section className="panel detail-panel"><h2>字幕或转录</h2><div className="body-text">{transcript}</div></section>}
            {!!note.versions?.length && <section className="panel detail-panel"><h2>原始快照</h2>
              <div className="version-list">{note.versions.map((version, index) => <details key={version.id ?? version.snapshot_id ?? index}>
                <summary>{version.title || '笔记快照'} <span>{formatDate(version.created_at)}</span></summary>
                {version.body && <div className="body-text">{version.body}</div>}
              </details>)}</div>
            </section>}
          </div>
          <aside className="detail-sidebar">
            <section className="panel detail-panel">
              <h2>归档信息</h2>
              <dl className="info-list">
                <div><dt>保存状态</dt><dd><Status value={note.status} /></dd></div>
                {note.status_reason && <div><dt>状态说明</dt><dd>{note.status_reason}</dd></div>}
                <div><dt>原始专辑</dt><dd>{note.albums.length ? note.albums.map((album) => album.name).join('、') : note.albums_known ? '未归档' : '归属未知'}</dd></div>
                <div><dt>来源平台</dt><dd>{note.platform || '未知'}</dd></div>
                {note.source_id && <div><dt>来源编号</dt><dd>{note.source_id}</dd></div>}
                <div><dt>原始链接</dt><dd>{originalLink ? <a className="inline-link" href={originalLink} target="_blank" rel="noreferrer">查看链接 <ArrowUpRight size={13} /></a> : '未保存'}</dd></div>
                {!!note.imports?.length && <div><dt>导入批次</dt><dd>{note.imports.map((entry, index) => <a className="inline-link" href={`#/imports/${entry.batch_id}`} key={`${entry.batch_id}-${index}`}>#{entry.batch_id} {entry.filename}</a>)}</dd></div>}
              </dl>
            </section>
            {Object.keys(note.metadata ?? {}).length > 0 && <details className="panel detail-panel metadata-panel"><summary>其他元数据</summary><pre>{JSON.stringify(note.metadata, null, 2)}</pre></details>}
          </aside>
        </div>
      </>}
    </>
  );
}

function Media({ asset }: { asset: Asset }) {
  const path = assetPath(asset);
  const source = safeUrl(asset.source_url);
  const label = asset.name || '附件';

  if (!path) return <div className="attachment"><FileText size={18} /><div>{label}<small>没有已保存的文件</small></div>{source && <a href={source} target="_blank" rel="noreferrer" aria-label={`打开${label}来源链接`}><ArrowUpRight size={17} /></a>}</div>;
  if (/^image\/(png|jpeg|gif|webp|avif)$/.test(asset.mime)) {
    return <figure className="media"><a href={path} download={label}><img src={path} alt={label} loading="lazy" /></a><figcaption>{label}</figcaption></figure>;
  }
  if (asset.mime?.startsWith('video/')) {
    return <figure className="media"><video src={path} controls preload="metadata" aria-label={label} /><figcaption><a href={path} download={label}>{label} <ArrowDownToLine size={14} /></a></figcaption></figure>;
  }
  if (asset.mime?.startsWith('audio/')) {
    return <figure className="media"><audio src={path} controls preload="metadata" aria-label={label} /><figcaption>{label}</figcaption></figure>;
  }
  return <a className="attachment" href={path} download={label}><FileText size={18} />{label}<ArrowDownToLine size={16} /></a>;
}

function Imports({ revision, onChange, onToast }: { revision: number; onChange: () => void; onToast: (message: string) => void }) {
  const batches = useRequest<Batch[]>('/batches', revision);
  const currentBatch = useRoute().match(/^\/imports\/(\d+)$/)?.[1];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [dragging, setDragging] = useState(false);
  const [selected, setSelected] = useState<File[]>([]);

  function selectFiles(files: File[]) {
    if (busy || files.length === 0) return;
    const accepted: File[] = [];
    const rejected: string[] = [];
    for (const file of files) {
      if (!/\.(csv|json|md|markdown|zip)$/i.test(file.name)) {
        rejected.push(`${file.name}：暂不支持此文件格式。`);
      } else if (file.size === 0 || file.size > 128 * 1024 * 1024) {
        rejected.push(`${file.name}：文件大小须在 1 字节至 128 MiB 之间。`);
      } else {
        accepted.push(file);
      }
    }
    setSelected(accepted);
    setError(rejected.join('\n'));
  }

  async function importFiles(files: File[]) {
    if (busy || files.length === 0) return;
    setBusy(true);
    setError('');
    let latest: Batch | undefined;
    const failures: string[] = [];
    try {
      for (const file of files) {
        try {
          latest = await api<Batch>(`/import?filename=${encodeURIComponent(file.name)}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/octet-stream' },
            body: file,
          });
        } catch (failure) {
          failures.push(`${file.name}：${message(failure)}`);
        }
      }
      if (latest) {
        location.hash = `/imports/${latest.id}`;
        setSelected([]);
        if (failures.length === 0) onToast('导入结果已记录');
      }
      if (failures.length) setError(failures.join('\n'));
    } finally {
      setBusy(false);
      onChange();
    }
  }

  return (
    <>
      <Heading title="导入与批次" description="将本地文件加入收藏库，查看每次导入的记录和结果。" />
      <section className={`drop-zone ${dragging ? 'dragging' : ''}`}
        onDragOver={(event) => { event.preventDefault(); if (!busy) setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => { event.preventDefault(); setDragging(false); selectFiles(Array.from(event.dataTransfer.files)); }}>
        <span className="drop-icon"><Upload size={24} strokeWidth={1.65} /></span>
        <h2>导入本地文件</h2>
        <p>拖入文件，或选择 CSV、JSON、Markdown、ZIP 文件。</p>
        <input type="file" id="import-files" className="visually-hidden" multiple accept=".csv,.json,.md,.markdown,.zip" disabled={busy}
          onChange={(event) => { selectFiles(Array.from(event.currentTarget.files ?? [])); event.currentTarget.value = ''; }} />
        <label className={`button ${selected.length > 0 ? 'secondary' : 'primary'} file-label ${busy ? 'is-disabled' : ''}`} htmlFor="import-files">
          {busy ? <LoaderCircle size={17} className="spin" /> : <Plus size={17} />} {busy ? '正在导入…' : '选择文件'}
        </label>
      </section>
      <ErrorCard error={error || batches?.error} onRetry={batches?.error ? onChange : undefined} />
      {selected.length > 0 && (
        <section className="panel detail-panel preflight">
          <h2>待导入文件</h2>
          <ul>
            {selected.map((file, index) => <li key={`${file.name}-${index}`}><FileText size={17} /><span>{file.name}</span><small>{formatSize(file.size)}</small></li>)}
          </ul>
          <div className="preflight-actions">
            <button className="button secondary" type="button" disabled={busy} onClick={() => setSelected([])}>移除选择</button>
            <button className="button primary" type="button" disabled={busy} onClick={() => void importFiles(selected)}>确认导入</button>
          </div>
        </section>
      )}
      {currentBatch && <BatchDetail key={currentBatch} id={currentBatch} revision={revision} onChange={onChange} onToast={onToast} />}
      <section className="panel batches-panel">
        <div className="section-head"><div className="section-title"><h2>导入历史</h2>{batches?.data && <span>{batches.data.length} 批</span>}</div></div>
        {!batches && <Loading />}
        {batches?.data?.length ? (
          <div className="batch-list">
            {batches.data.map((batch) => <a href={`#/imports/${batch.id}`} className="batch-row" key={batch.id}>
              <div className="metric-icon"><FileText size={17} /></div>
              <div className="batch-copy"><strong>{batch.filename}</strong><span>#{batch.id} · {formatDate(batch.created_at)}</span></div>
              <Status value={batch.status} batch /><ChevronRight size={17} className="muted" />
            </a>)}
          </div>
        ) : batches?.data && <p className="batch-empty">导入文件后，批次记录会显示在这里。</p>}
      </section>
    </>
  );
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

function BatchDetail({ id, revision, onChange, onToast }: { id: string; revision: number; onChange: () => void; onToast: (message: string) => void }) {
  const result = useRequest<Batch>(`/batches/${id}`, revision);
  const batch = result?.data;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const failedRows = batch?.items?.filter((item) => item.error) ?? [];

  async function resume() {
    setBusy(true);
    setError('');
    try {
      await api<Batch>(`/batches/${id}/resume`, { method: 'POST' });
      onToast('批次结果已更新');
      onChange();
    } catch (failure) {
      setError(message(failure));
    } finally {
      setBusy(false);
    }
  }

  return <section className="panel detail-panel batch-detail">
    <div className="batch-detail-head"><h2>批次 #{id}</h2><a href="#/imports" className="icon-button" aria-label="关闭批次详情"><X size={17} /></a></div>
    {!result && <Loading />}
    <ErrorCard error={error || result?.error} />
    {batch && <>
      <div className="batch-detail-row"><strong>{batch.filename}</strong><Status value={batch.status} batch /></div>
      <div className="result-counts">
        {[['总计', batch.expected_count], ['新增', batch.imported_count], ['更新', batch.updated_count], ['重复', batch.duplicate_count], ['失败', batch.failed_count]].map(([label, count]) =>
          <div key={label}><strong>{count}</strong><span>{label}</span></div>,
        )}
      </div>
      {batch.error && <ErrorCard error={batch.error} />}
      {failedRows.length > 0 && <details className="error-list"><summary>查看失败条目（{failedRows.length} 条）</summary>
        <ul>{failedRows.map((row) => <li key={row.position}>第 {row.position} 条 · {row.error}</li>)}</ul>
      </details>}
      {batch.status !== 'complete' && <button type="button" className="button secondary" disabled={busy} onClick={resume}>
        {busy ? <LoaderCircle size={16} className="spin" /> : <RotateCcw size={16} />} {busy ? '正在处理…' : '继续或重试'}
      </button>}
    </>}
  </section>;
}

function Backup() {
  return <>
    <Heading title="备份与恢复" description="把整个收藏库带走，或从备份在新的数据目录重新打开。" />
    <div className="backup-grid">
      <section className="panel backup-panel">
        <span className="drop-icon"><ArrowDownToLine size={23} strokeWidth={1.65} /></span>
        <h2>导出完整备份</h2>
        <p>备份包含 SQLite 数据库、原始导入文件、已保存的媒体与校验清单。</p>
        <p>导出成功后，数据目录的 <code>backups</code> 文件夹也会保留一份。</p>
        <a className="button primary" href="/api/backup" download><ArrowDownToLine size={17} /> 下载备份 ZIP</a>
      </section>
      <section className="panel backup-panel">
        <span className="drop-icon"><Database size={23} strokeWidth={1.65} /></span>
        <h2>恢复到新目录</h2>
        <ol>
          <li>保留你的备份 ZIP 文件。</li>
          <li>参考 README 的恢复步骤，恢复到一个新的数据目录。</li>
          <li>打开恢复的库，核对笔记、专辑和媒体。</li>
        </ol>
        <p className="backup-note"><LockKeyhole size={15} /> 恢复不会覆盖正在使用的收藏库。</p>
      </section>
    </div>
  </>;
}

createRoot(document.getElementById('root')!).render(<App />);
