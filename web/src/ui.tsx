import Day from './Day'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Activity, api, Collector, CollectorSession, errorText, isUnauthorized, Page, Source } from './api'
import { Activity as ActivityIcon, ArrowDown, ArrowRight, Clock3, Eye, EyeOff, KeyRound, Laptop, LogOut, RefreshCw, Shield, Smartphone, Globe2, X } from 'lucide-react'
import { formatDate, getLanguage, Language, localizeDOM, setLanguage } from './i18n'
import { logoutWithDeadline } from './logout'

type Tab = 'day' | 'history' | 'sessions' | 'security'
const sourceNames: Record<Source, string> = { android: 'Android', browser_extension: 'Браузер', windows_agent: 'Windows' }
const sourceIcons: Record<Source, typeof Smartphone> = { android: Smartphone, browser_extension: Globe2, windows_agent: Laptop }
const localInputDate = (date: Date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
const isoFromInput = (value: string) => new Date(value).toISOString()
const dateLabel = (value: string, withTime = true) => formatDate(value, getLanguage(), withTime)

export default function App() {
  const [authenticated, setAuthenticated] = useState<boolean | null>(null)
  const [tab, setTab] = useState<Tab>('day')
  const [checking, setChecking] = useState(true)
  const [toast, setToast] = useState('')
  const [backupError, setBackupError] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const leavingRef = useRef(false)
  const [loginBusy, setLoginBusy] = useState(false)
  const [language, setLanguageState] = useState<Language>(getLanguage)
  const languageRef = useRef(language)
  languageRef.current = language
  const markUnauthorized = useCallback(() => setAuthenticated(false), [])
  const changeLanguage = (next: Language) => { setLanguage(next); setLanguageState(next) }

  useLayoutEffect(() => {
    const root = document.querySelector<HTMLElement>('.login-page, .app-shell, .boot')
    if (!root) return
    document.documentElement.lang = language
    document.title = language === 'en' ? 'Gaze — activity history' : 'Gaze — история активности'
    localizeDOM(root, language)
    const observer = new MutationObserver(() => localizeDOM(root, languageRef.current))
    observer.observe(root, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['aria-label', 'placeholder', 'title'] })
    return () => observer.disconnect()
  }, [language, authenticated, checking, tab, toast])

  const checkSession = useCallback(async () => {
    setChecking(true)
    try { await api.sessions(); setAuthenticated(true) }
    catch (e) { setAuthenticated(false); if (!isUnauthorized(e)) setToast(errorText(e)) }
    finally { setChecking(false) }
  }, [])
  useEffect(() => { void checkSession() }, [checkSession])
  useEffect(() => {
    if (!authenticated) { setBackupError(false); return }
    let active = true
    const refresh = () => { void api.backupStatus().then(s => {
      if (active) setBackupError(s.last_attempt?.result === 'failed')
    }).catch(() => {}) }
    refresh()
    const timer = setInterval(refresh, 60000)
    window.addEventListener('focus', refresh)
    return () => { active = false; clearInterval(timer); window.removeEventListener('focus', refresh) }
  }, [authenticated])
  useEffect(() => { if (!toast) return; const timer = setTimeout(() => setToast(''), 5000); return () => clearTimeout(timer) }, [toast])

  async function login(password: string) {
    setLoginBusy(true)
    try { await api.login(password); setAuthenticated(true); setTab('day'); setToast('Вы вошли в Gaze') }
    catch (e) { setToast(errorText(e, 'Ошибка подключения')) }
    finally { setLoginBusy(false) }
  }
  async function logout() {
    if (leavingRef.current) return
    leavingRef.current = true
    setLeaving(true)
    try { await logoutWithDeadline(); setAuthenticated(false); setToast('Вы вышли из Gaze') }
    catch (e) {
      if (isUnauthorized(e)) { setAuthenticated(false); setToast('Вы вышли из Gaze') }
      else setToast('Ошибка подключения. Выход не подтверждён.')
    } finally { leavingRef.current = false; setLeaving(false) }
  }

  if (checking || authenticated === null) return <div className="boot"><div className="brand-mark">g</div><span className="spinner" />Загружаем Gaze</div>
  if (!authenticated) return <Login onLogin={login} busy={loginBusy} toast={toast} language={language} onLanguageChange={changeLanguage} />
  return <div className="app-shell">
    <header className="gaze-head">
      <button className="gaze-logo" onClick={() => setTab('day')}><img src="/gaze-eye.svg" alt=""/>GAZE</button>
      <nav className="gaze-tabs" aria-label="Разделы">
        <button className={tab === 'day' ? 'active' : ''} onClick={() => setTab('day')}><Clock3 size={18}/>{language === 'ru' ? 'Мой день' : 'My day'}</button>
        <button className={tab === 'history' ? 'active' : ''} onClick={() => setTab('history')}><ActivityIcon size={18}/>История</button>
        <button className={tab === 'sessions' ? 'active' : ''} onClick={() => setTab('sessions')}><Laptop size={18}/>Устройства</button>
        <button className={tab === 'security' ? 'active' : ''} onClick={() => setTab('security')}><Shield size={18}/>Безопасность</button>
      </nav>
      <div className="gaze-tools">
        <button onClick={() => changeLanguage(language === 'ru' ? 'en' : 'ru')}>{language === 'ru' ? 'EN' : 'RU'}</button>
        <button aria-label="Обновить" onClick={() => window.location.reload()}><RefreshCw size={17}/></button>
        <button onClick={logout} disabled={leaving}><LogOut size={17}/>{leaving ? 'Выходим…' : 'Выйти'}</button>
      </div>
    </header>
    <main className="main-area">
      <div className="content">
        {backupError && <p role="alert" className="inline-error">Последняя попытка резервного копирования завершилась ошибкой. Проверьте `gaze backup status` на сервере.</p>}
        {tab === 'day' && <Day en={language === 'en'} logout={markUnauthorized}/>}
        {tab === 'history' && <History onUnauthorized={markUnauthorized} />}
        {tab === 'sessions' && <Sessions onUnauthorized={markUnauthorized} onError={setToast} />}
        {tab === 'security' && <Security onUnauthorized={markUnauthorized} onError={setToast} />}
      </div>
    </main>
    {toast && <div role="status" className="toast"><span className="toast-dot"/>{toast}<button aria-label="Закрыть" onClick={() => setToast('')}><X size={15}/></button></div>}
  </div>
}

function Login({ onLogin, busy, toast, language, onLanguageChange }: { onLogin: (password: string) => void; busy: boolean; toast: string; language: Language; onLanguageChange: (language: Language) => void }) {
  const [password, setPassword] = useState('')
  const [visible, setVisible] = useState(false)
  return <div className="login-page"><button className="language-toggle login-language" onClick={() => onLanguageChange(language === 'ru' ? 'en' : 'ru')}>{language === 'ru' ? 'EN' : 'RU'}</button><div className="login-decor decor-one"/><div className="login-decor decor-two"/><div className="login-card"><a className="brand login-brand"><span className="brand-mark">g</span><span>gaze<span className="brand-dot">.</span></span></a><div className="login-icon"><ActivityIcon size={23}/></div><p className="eyebrow">ВАШЕ ЛИЧНОЕ ПРОСТРАНСТВО</p><h1>С возвращением</h1><p className="login-subtitle">Войдите, чтобы посмотреть историю активности и управлять устройствами.</p>
    <form onSubmit={e => { e.preventDefault(); if (password.length) onLogin(password) }}><label htmlFor="login-password">Пароль</label><div className="password-field"><input id="login-password" type={visible ? 'text' : 'password'} autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} placeholder="Введите пароль" autoFocus/><button type="button" aria-label={visible ? 'Скрыть пароль' : 'Показать пароль'} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={17}/> : <Eye size={17}/>}</button></div><button className="primary full" disabled={busy || !password}>{busy ? <><span className="spinner light"/>Входим…</> : <>Войти в Gaze<ArrowRight size={17}/></>}</button></form>
    {toast && <div role="alert" className="form-error">{toast}</div>}<div className="login-foot"><Shield size={14}/> Ваши данные защищены сквозной авторизацией</div></div><div className="copyright">Gaze <span>·</span> Ваше время, в фокусе</div></div>
}

function History({ onUnauthorized }: { onUnauthorized: () => void }) {
  const now = new Date()
  const [from, setFrom] = useState(localInputDate(new Date(now.getTime() - 7 * 86400000)))
  const [to, setTo] = useState(localInputDate(now))
  const [source, setSource] = useState('')
  const [target, setTarget] = useState('')
  const [collector, setCollector] = useState('')
  const [page, setPage] = useState<Page>({ items: [], next_cursor: null })
  const [historyError, setHistoryError] = useState('')
  const [loading, setLoading] = useState(false)
  const [searched, setSearched] = useState(false)
  const [requestNum, setRequestNum] = useState(0)
  const [applied, setApplied] = useState<{ from: string; to: string; source: string; target: string; collector: string; cursor: string | null } | null>(null)
  const [collectors, setCollectors] = useState<Collector[]>([])
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  const load = useCallback(async () => {
    if (!applied) return
    if (!applied.from || !applied.to || new Date(applied.from) >= new Date(applied.to)) { setHistoryError('Начало периода должно быть раньше окончания.'); setPage({ items: [], next_cursor: null }); return }
    setLoading(true); setHistoryError('')
    const q = new URLSearchParams({ from: isoFromInput(applied.from), to: isoFromInput(applied.to), limit: '100' })
    if (applied.source) q.set('source', applied.source)
    if (applied.target.trim()) q.set('target_id', applied.target.trim())
    if (applied.collector) q.set('collector_id', applied.collector)
    if (applied.cursor) q.set('cursor', applied.cursor)
    try { const result = await api.history(q); setPage(result); setSearched(true) }
    catch (e) { if (isUnauthorized(e)) onUnauthorized(); else setHistoryError(errorText(e, 'Ошибка загрузки')); setPage({ items: [], next_cursor: null }) }
    finally { setLoading(false) }
  }, [applied, onUnauthorized])
  useEffect(() => {
    let active = true
    if (!from || !to || new Date(from) >= new Date(to)) { setCollectors([]); return }
    api.collectors(isoFromInput(from), isoFromInput(to)).then(x => {
      if (active) { setCollectors(x); setCollector(current => x.some(c => c.collector_id === current) ? current : '') }
    }).catch(e => { if (active) { setCollectors([]); if (isUnauthorized(e)) onUnauthorized() } })
    return () => { active = false }
  }, [from, to, onUnauthorized])
  useEffect(() => { if (requestNum > 0) void load() }, [requestNum, load])
  const apply = () => { setApplied({ from, to, source, target, collector, cursor: null }); setSearched(true); setRequestNum(n => n + 1) }
  const reset = () => { const end = new Date(); setFrom(localInputDate(new Date(end.getTime() - 7 * 86400000))); setTo(localInputDate(end)); setSource(''); setTarget(''); setCollector(''); setHistoryError(''); setSearched(false); setPage({ items: [], next_cursor: null }) }
  const next = () => { if (page.next_cursor && applied) { setApplied({ ...applied, cursor: page.next_cursor }); setRequestNum(n => n + 1) } }
  const activeFilters = [applied?.source && sourceNames[applied.source as Source], applied?.target && `«${applied.target}»`, applied?.collector && 'Устройство'].filter(Boolean)
  return <>
    <div className="page-heading"><div><p className="eyebrow">ВАШ ЦИФРОВОЙ СЛЕД</p><h1>История активности</h1><p className="subheading">Посмотрите, чем вы занимались на своих устройствах.</p></div><div className="range-chip"><Clock3 size={15}/> Временная зона: {tz}</div></div>
    <section className="filter-card"><div className="filter-top"><div><h2>Параметры истории</h2><p>Выберите период и настройте фильтры</p></div><button className="text-button" onClick={reset}>Сбросить</button></div><div className="filter-grid"><div className="field"><label htmlFor="date-from">Начало периода</label><input id="date-from" type="datetime-local" value={from} onChange={e => setFrom(e.target.value)}/></div><div className="field"><label htmlFor="date-to">Конец периода</label><input id="date-to" type="datetime-local" value={to} onChange={e => setTo(e.target.value)}/></div><div className="field"><label htmlFor="source-filter">Источник</label><select id="source-filter" value={source} onChange={e => setSource(e.target.value)}><option value="">Все устройства</option><option value="android">Android</option><option value="browser_extension">Браузер</option><option value="windows_agent">Windows</option></select></div><div className="field"><label htmlFor="target-filter">Приложение или сайт</label><input id="target-filter" value={target} onChange={e => setTarget(e.target.value)} placeholder="Например, github.com"/></div><div className="field collector-field"><label htmlFor="collector-filter">Экземпляр устройства</label><select id="collector-filter" value={collector} onChange={e => setCollector(e.target.value)}><option value="">Все экземпляры</option>{collectors.map(c => <option key={c.collector_id} value={c.collector_id}>{c.name}</option>)}</select></div><button className="primary search-button" onClick={apply} disabled={loading}>{loading ? <span className="spinner light"/> : <ArrowRight size={16}/>}Показать историю</button></div>{historyError && <p role="alert" className="inline-error">{historyError}</p>}</section>
    <div className="results-heading"><div><h2>Активность</h2><span className="result-count">{searched && !historyError ? `${page.items.length} записей на странице` : 'События за выбранный период'}</span></div>{activeFilters.length > 0 && <div className="chips">{activeFilters.map((x, i) => <span key={i} className="chip">{x}</span>)}</div>}</div>
    {loading && <div className="table-loading"><span className="spinner"/> Загружаем историю…</div>}
    {!loading && historyError && <Empty icon={<ActivityIcon size={22}/>} title="Ошибка загрузки" text="Не удалось получить историю. Проверьте подключение и повторите запрос." action={<button className="secondary" onClick={apply}><RefreshCw size={15}/>Повторить</button>}/>}
    {!loading && !historyError && searched && page.items.length === 0 && <Empty icon={<ActivityIcon size={22}/>} title="Нет данных" text="За этот период активности не найдено. Попробуйте изменить период или фильтры." action={<button className="secondary" onClick={reset}>Сбросить фильтры</button>}/>}
    {!loading && !searched && <div className="welcome-panel"><div className="welcome-icon"><ActivityIcon size={23}/></div><div><h3>Всё важное — в одном месте</h3><p>Выберите период и нажмите «Показать историю», чтобы увидеть активность с ваших устройств.</p></div><ArrowDown size={19}/></div>}
    {!loading && searched && !historyError && page.items.length > 0 && <><div className="activity-table-wrap"><table className="activity-table"><thead><tr><th>ПРИЛОЖЕНИЕ / САЙТ</th><th>УСТРОЙСТВО</th><th>ВРЕМЯ</th><th>ДЛИТЕЛЬНОСТЬ</th></tr></thead><tbody>{page.items.map(row => <ActivityRow key={row.interval_id} item={row} collectorName={collectors.find(c => c.collector_id === row.collector_id)?.name}/>)}</tbody></table></div><div className="pagination"><span>Показано {page.items.length} записей</span><button className="secondary" onClick={next} disabled={!page.next_cursor || loading}>Следующая страница<ArrowRight size={15}/></button></div></>}
    <p className="timezone-note">Время показано в зоне {tz}. Данные отображаются без изменений.</p>
  </>
}

function ActivityRow({ item, collectorName }: { item: Activity; collectorName?: string }) {
  const Icon = sourceIcons[item.source]
  const seconds = Math.max(0, Math.round((new Date(item.ended_at).getTime() - new Date(item.started_at).getTime()) / 1000))
  const language = getLanguage()
  const duration = language === 'en'
    ? seconds < 60 ? `${seconds} sec` : `${Math.floor(seconds / 60)} min${seconds % 60 ? ` ${seconds % 60} sec` : ''}`
    : seconds < 60 ? `${seconds} сек` : `${Math.floor(seconds / 60)} мин${seconds % 60 ? ` ${seconds % 60} сек` : ''}`
  return <tr><td><div className="target-cell"><span className={`target-icon ${item.target_type}`}><Globe2 size={16}/></span><div><strong>{item.target_id}</strong><span>{item.target_type === 'website' ? 'Веб-сайт' : 'Приложение'}</span></div></div></td><td><span className={`device-badge ${item.source}`}><Icon size={14}/>{collectorName || sourceNames[item.source]}</span></td><td><div className="time-cell">{dateLabel(item.started_at)}<span>до {new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' }).format(new Date(item.ended_at))}</span></div></td><td><span className="duration">{duration}</span></td></tr>
}

function Empty({ icon, title, text, action }: { icon: React.ReactNode; title: string; text: string; action?: React.ReactNode }) { return <div className="empty-card"><div className="empty-icon">{icon}</div><h3>{title}</h3><p>{text}</p>{action}</div> }

function Sessions({ onUnauthorized, onError }: { onUnauthorized: () => void; onError: (message: string) => void }) {
  const [items, setItems] = useState<CollectorSession[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [confirmAll, setConfirmAll] = useState(false)
  const load = useCallback(async () => { setLoading(true); setError(''); try { setItems(await api.sessions()) } catch (e) { if (isUnauthorized(e)) onUnauthorized(); else setError(errorText(e)); } finally { setLoading(false) } }, [onUnauthorized])
  useEffect(() => { void load() }, [load])
  async function rename(s: CollectorSession) {
    let name = s.collector_name || ''
    while (true) {
      const input = window.prompt('Имя сборщика', name)
      if (input === null) return
      name = input.trim()
      if (!name || name.length > 80) { onError('Введите имя длиной до 80 символов'); continue }
      try { await api.renameCollector(s.collector_id, name); await load(); return }
      catch (e) {
        if (isUnauthorized(e)) { onUnauthorized(); return }
        if ((e as { code?: string }).code === 'collector_name_conflict') { onError('Имя уже используется'); continue }
        onError(errorText(e)); return
      }
    }
  }
  async function revoke(id: string) { setBusy(id); try { await api.revoke(id); setItems(prev => prev.filter(s => s.session_id !== id)); onError('Сессия устройства завершена') } catch (e) { if (isUnauthorized(e)) onUnauthorized(); else { onError(errorText(e)); if ((e as { code?: string }).code === 'session_not_found') void load() } } finally { setBusy('') } }
  async function revokeAll() { setBusy('all'); try { await api.revokeAll(); setItems([]); onError('Все сессии устройств завершены'); setConfirmAll(false) } catch (e) { if (isUnauthorized(e)) onUnauthorized(); else onError(errorText(e)) } finally { setBusy('') } }
  const grouped = useMemo(() => items.reduce<Record<string, CollectorSession[]>>((acc, s) => { (acc[s.client_type] ||= []).push(s); return acc }, {}), [items])
  return <><div className="page-heading"><div><p className="eyebrow">ПОДКЛЮЧЁННЫЕ КЛИЕНТЫ</p><h1>Ваши устройства</h1><p className="subheading">Управляйте сессиями устройств, которые собирают вашу активность.</p></div><button className="secondary refresh-button" onClick={() => void load()} disabled={loading}><RefreshCw size={15}/>Обновить список</button></div><section className="stat-row"><div className="stat-card"><span className="stat-icon blue"><Laptop size={19}/></span><div><strong>{items.length}</strong><span>Активных сессий</span></div></div><div className="stat-card"><span className="stat-icon green"><Shield size={19}/></span><div><strong>Защищено</strong><span>Сессии авторизованы</span></div></div></section><div className="section-title-row"><div><h2>Сессии сборщиков</h2><p>Неактивные устройства остаются в списке, пока сессия действует.</p></div>{items.length > 0 && <button className="danger-ghost" onClick={() => setConfirmAll(true)}><LogOut size={15}/>Завершить все</button>}</div>{error && <div className="error-banner" role="alert">{error}<button onClick={() => void load()}>Повторить</button></div>}{loading ? <div className="empty-card"><span className="spinner"/>Загружаем устройства…</div> : !error && items.length === 0 ? <Empty icon={<Laptop size={22}/>} title="Нет подключённых устройств" text="Когда вы войдёте в Gaze на телефоне, компьютере или в браузере, устройства появятся здесь."/> : !error && Object.entries(grouped).map(([type, sessions]) => { const Icon = sourceIcons[type as Source]; return <section className="device-section" key={type}><div className="device-section-heading"><span className={`device-heading-icon ${type}`}><Icon size={17}/></span><div><strong>{sourceNames[type as Source]}</strong><span>{sessions.length} {sessions.length === 1 ? 'устройство' : sessions.length < 5 ? 'устройства' : 'устройств'}</span></div></div>{sessions.map(s => <div className="session-card" key={s.session_id}><div className="session-main"><div className="session-avatar"><Icon size={18}/></div><div className="session-copy"><strong>{s.collector_name || sourceNames[s.client_type]}</strong><span>Последняя активность: {dateLabel(s.last_used_at)}</span></div></div><div className="session-meta"><span>Вход {dateLabel(s.created_at, false)}</span><span>Истекает {dateLabel(s.expires_at, false)}</span></div><button className="secondary" onClick={() => void rename(s)}>Переименовать</button><button className="danger-ghost revoke-button" onClick={() => void revoke(s.session_id)} disabled={busy === s.session_id} aria-label={`Завершить сессию ${s.collector_id}`}>{busy === s.session_id ? <span className="spinner small-spinner"/> : <LogOut size={15}/>}Завершить</button></div>)}</section> })}<p className="timezone-note">Даты отображаются в зоне {Intl.DateTimeFormat().resolvedOptions().timeZone}.</p>{confirmAll && <Dialog title="Завершить все сессии?" onClose={() => setConfirmAll(false)}><p>Все сессии Android, Windows и браузерных расширений будут завершены. Веб-сессия останется активной.</p><div className="dialog-actions"><button className="secondary" onClick={() => setConfirmAll(false)}>Отмена</button><button className="danger-button" onClick={() => void revokeAll()} disabled={busy === 'all'}>{busy === 'all' ? 'Завершаем…' : 'Завершить все'}</button></div></Dialog>}</>
}

function Security({ onUnauthorized, onError }: { onUnauthorized: () => void; onError: (message: string) => void }) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [visible, setVisible] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [askRevoke, setAskRevoke] = useState(false)
  async function validate(e: React.FormEvent) {
    e.preventDefault(); setError('')
    if ([...next].length < 15 || [...next].length > 128) { setError('Новый пароль должен содержать от 15 до 128 символов.'); return }
    if (next !== confirm) { setError('Новые пароли не совпадают.'); return }
    setBusy(true)
    try { await api.validatePassword(current, next); setAskRevoke(true) }
    catch (e) { if (isUnauthorized(e)) onUnauthorized(); else setError(errorText(e, 'Ошибка подключения')) }
    finally { setBusy(false) }
  }
  async function change(revoke: boolean) {
    setBusy(true); setError('')
    try { await api.changePassword(current, next, revoke); setAskRevoke(false); setCurrent(''); setNext(''); setConfirm(''); onError(revoke ? 'Пароль изменён. Выполните вход снова.' : 'Пароль успешно изменён.'); if (revoke) onUnauthorized() }
    catch (e) { if (isUnauthorized(e)) onUnauthorized(); else setError(errorText(e, 'Ошибка подключения')) }
    finally { setBusy(false) }
  }
  return <><div className="page-heading"><div><p className="eyebrow">ЗАЩИТА АККАУНТА</p><h1>Безопасность</h1><p className="subheading">Обновляйте пароль и контролируйте доступ к вашему аккаунту.</p></div></div><div className="security-layout"><section className="security-card"><div className="card-icon"><KeyRound size={20}/></div><h2>Изменить пароль</h2><p className="card-description">Введите текущий пароль и придумайте новый. Не используйте пароли, которыми пользуетесь на других сайтах.</p><form className="security-form" onSubmit={validate}><PasswordInput id="current" label="Текущий пароль" value={current} onChange={setCurrent} visible={visible} toggle={() => setVisible(!visible)}/><PasswordInput id="new" label="Новый пароль" value={next} onChange={setNext} visible={visible} toggle={() => setVisible(!visible)} hint="От 15 до 128 символов"/><PasswordInput id="confirm" label="Повторите новый пароль" value={confirm} onChange={setConfirm} visible={visible} toggle={() => setVisible(!visible)}/>{error && <p className="inline-error" role="alert">{error}</p>}<button className="primary" disabled={busy || !current || !next || !confirm}>{busy ? <><span className="spinner light"/>Проверяем…</> : 'Продолжить'}<ArrowRight size={16}/></button></form></section><aside className="security-aside"><div className="security-aside-icon"><Shield size={20}/></div><h3>Надёжный пароль</h3><p>Используйте пароль длиной от 15 до 128 символов. Можно использовать любые символы и пробелы.</p><div className="aside-rule"/><div className="privacy-line"><span className="privacy-check">✓</span><span>Только вы управляете доступом к аккаунту</span></div></aside></div>{askRevoke && <Dialog title="Завершить все активные сессии?" onClose={() => setAskRevoke(false)}><p>При выборе «Да» все устройства, включая текущий браузер, выйдут из аккаунта. При выборе «Нет» они останутся подключёнными.</p>{error && <p className="inline-error" role="alert">{error}</p>}<div className="dialog-actions"><button className="secondary" onClick={() => setAskRevoke(false)} disabled={busy}>Отмена</button><button className="secondary" onClick={() => void change(false)} disabled={busy}>Нет, оставить</button><button className="danger-button" onClick={() => void change(true)} disabled={busy}>{busy ? 'Сохраняем…' : 'Да, завершить'}</button></div></Dialog>}</>
}

function PasswordInput({ id, label, value, onChange, visible, toggle, hint }: { id: string; label: string; value: string; onChange: (v: string) => void; visible: boolean; toggle: () => void; hint?: string }) { return <div className="field"><label htmlFor={id}>{label}</label><div className="password-field"><input id={id} type={visible ? 'text' : 'password'} value={value} onChange={e => onChange(e.target.value)} autoComplete={id === 'current' ? 'current-password' : 'new-password'}/><button type="button" aria-label={visible ? 'Скрыть пароль' : 'Показать пароль'} onClick={toggle}>{visible ? <EyeOff size={16}/> : <Eye size={16}/>}</button></div>{hint && <span className="field-hint">{hint}</span>}</div> }
function Dialog({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) { return <div className="modal-backdrop" role="presentation" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}><section className="dialog" role="dialog" aria-modal="true" aria-labelledby="dialog-title"><button className="dialog-close" aria-label="Закрыть" onClick={onClose}><X size={17}/></button><div className="dialog-icon"><Shield size={19}/></div><h2 id="dialog-title">{title}</h2>{children}</section></div> }
