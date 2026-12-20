export type Language = 'ru' | 'en'

const ruToEn: Record<string, string> = {
  'Последняя попытка резервного копирования завершилась ошибкой. Проверьте статус резервного копирования на сервере.': 'The last backup attempt failed. Check the backup status on the server.',
  'Пароль успешно изменён': 'Password changed successfully',
  'Загружаем Gaze': 'Loading Gaze',
  'РАБОЧЕЕ ПРОСТРАНСТВО': 'WORKSPACE',
  'История': 'History', 'Устройства': 'Devices', 'Безопасность': 'Security',
  'Мой аккаунт': 'My account', 'Личное пространство': 'Personal workspace', 'Выйти': 'Sign out', 'Выходим…': 'Signing out…',
  'История активности': 'Activity history', 'Ваши устройства': 'Your devices',
  'ЗАЩИТА АККАУНТА': 'ACCOUNT SECURITY', 'ПОДКЛЮЧЁННЫЕ КЛИЕНТЫ': 'CONNECTED CLIENTS', 'ВАШ ЦИФРОВОЙ СЛЕД': 'YOUR DIGITAL FOOTPRINT',
  'Обновить': 'Refresh', 'Закрыть': 'Close', 'Показать пароль': 'Show password', 'Скрыть пароль': 'Hide password',
  'ВАШЕ ЛИЧНОЕ ПРОСТРАНСТВО': 'YOUR PERSONAL SPACE', 'С возвращением': 'Welcome back',
  'Войдите, чтобы посмотреть историю активности и управлять устройствами.': 'Sign in to view your activity history and manage your devices.',
  'Пароль': 'Password', 'Введите пароль': 'Enter your password', 'Входим…': 'Signing in…', 'Войти в Gaze': 'Sign in to Gaze',
  'Ваши данные защищены сквозной авторизацией': 'Your data is protected by secure authentication', 'Ваше время, в фокусе': 'Your time, in focus',
  'Временная зона:': 'Time zone:', 'Время показано в зоне': 'Times are shown in', 'Даты отображаются в зоне': 'Dates are shown in', 'Данные отображаются без изменений.': 'Activity data is shown as recorded.',
  'Посмотрите, чем вы занимались на своих устройствах.': 'See what you were doing across your devices.',
  'Параметры истории': 'History filters', 'Выберите период и настройте фильтры': 'Choose a period and set filters', 'Сбросить': 'Reset',
  'Начало периода': 'From', 'Конец периода': 'To', 'Источник': 'Source', 'Все устройства': 'All sources', 'Браузер': 'Browser',
  'Приложение или сайт': 'App or website', 'Например, github.com': 'For example, github.com', 'Экземпляр устройства': 'Device instance', 'Все экземпляры': 'All instances',
  'Показать историю': 'Show history', 'Активность': 'Activity', 'События за выбранный период': 'Events in the selected period',
  'Начало периода должно быть раньше окончания.': 'The start of the period must be before its end.',
  'записей на странице': 'records on this page', 'Загружаем историю…': 'Loading activity…', 'Ошибка загрузки': 'Could not load activity',
  'Не удалось получить историю. Проверьте подключение и повторите запрос.': 'Activity could not be loaded. Check your connection and try again.', 'Повторить': 'Try again',
  'Нет данных': 'No activity found', 'За этот период активности не найдено. Попробуйте изменить период или фильтры.': 'No activity was found for this period. Try changing the period or filters.',
  'Сбросить фильтры': 'Clear filters', 'Всё важное — в одном месте': 'Your activity, all in one place',
  'Выберите период и нажмите «Показать историю», чтобы увидеть активность с ваших устройств.': 'Choose a period and select “Show history” to see activity from your devices.',
  'ПРИЛОЖЕНИЕ / САЙТ': 'APP / WEBSITE', 'УСТРОЙСТВО': 'DEVICE', 'ВРЕМЯ': 'TIME', 'ДЛИТЕЛЬНОСТЬ': 'DURATION',
  'Веб-сайт': 'Website', 'Приложение': 'Application', 'до': 'until', 'сек': 'sec', 'мин': 'min',
  'Показано': 'Showing', 'записей': 'records', 'Следующая страница': 'Next page',
  'Управляйте сессиями устройств, которые собирают вашу активность.': 'Manage sessions for devices that collect your activity.', 'Обновить список': 'Refresh list',
  'Активных сессий': 'Active sessions', 'Защищено': 'Protected', 'Сессии авторизованы': 'Sessions are authenticated',
  'Сессии сборщиков': 'Collector sessions', 'Неактивные устройства остаются в списке, пока сессия действует.': 'Offline devices stay listed while their sessions remain active.',
  'Завершить все': 'Sign out all', 'Нет подключённых устройств': 'No connected devices',
  'Когда вы войдёте в Gaze на телефоне, компьютере или в браузере, устройства появятся здесь.': 'Devices will appear here after you sign in to Gaze on a phone, computer, or browser.',
  'устройство': 'device', 'устройства': 'devices', 'устройств': 'devices', 'Последняя активность:': 'Last active:', 'Вход': 'Signed in', 'Истекает': 'Expires', 'Завершить': 'Sign out',
  'Завершить все сессии?': 'Sign out all sessions?', 'Все сессии Android, Windows и браузерных расширений будут завершены. Веб-сессия останется активной.': 'All Android, Windows, and browser extension sessions will end. Your web session will remain active.', 'Отмена': 'Cancel', 'Завершаем…': 'Signing out…',
  'Обновляйте пароль и контролируйте доступ к вашему аккаунту.': 'Update your password and control access to your account.',
  'Изменить пароль': 'Change password', 'Введите текущий пароль и придумайте новый. Не используйте пароли, которыми пользуетесь на других сайтах.': 'Enter your current password and choose a new one. Do not reuse passwords from other sites.',
  'Текущий пароль': 'Current password', 'Новый пароль': 'New password', 'Повторите новый пароль': 'Confirm new password', 'От 15 до 128 символов': '15 to 128 characters',
  'Продолжить': 'Continue', 'Проверяем…': 'Checking…', 'Надёжный пароль': 'A strong password', 'Используйте пароль длиной от 15 до 128 символов. Можно использовать любые символы и пробелы.': 'Use a password that is 15 to 128 characters long. Any characters and spaces are allowed.', 'Только вы управляете доступом к аккаунту': 'Only you control access to this account',
  'Завершить все активные сессии?': 'End all active sessions?', 'При выборе «Да» все устройства, включая текущий браузер, выйдут из аккаунта. При выборе «Нет» они останутся подключёнными.': 'Choose “Yes” to sign out all devices, including this browser. Choose “No” to keep them connected.', 'Нет': 'No', 'Да': 'Yes', 'Сохраняем…': 'Saving…',
  'Я': 'Me', 'Разделы': 'Sections',
  'Слишком много попыток. Попробуйте позже.': 'Too many attempts. Try again later.', 'Неверный пароль. Проверьте ввод и попробуйте ещё раз.': 'Incorrect password. Check it and try again.',
  'Текущий пароль указан неверно.': 'The current password is incorrect.', 'Новый пароль должен содержать от 15 до 128 символов.': 'The new password must be 15 to 128 characters long.',
  'Новые пароли не совпадают.': 'The new passwords do not match.', 'Ошибка подключения': 'Connection error', 'Ошибка подключения. Выход не подтверждён.': 'Connection error. Sign out was not confirmed.',
  'Сессия уже завершена. Обновите список.': 'This session has ended. Refresh the list.', 'Сессия устройства завершена': 'Device session ended', 'Все сессии устройств завершены': 'All device sessions ended',
  'Вы вошли в Gaze': 'You signed in to Gaze', 'Вы вышли из Gaze': 'You signed out of Gaze', 'Пароль изменён. Выполните вход снова.': 'Password changed. Sign in again.', 'Пароль успешно изменён.': 'Password changed successfully.',
}

const textState = new WeakMap<Text, { source: string; translated: string }>()
const attributeState = new WeakMap<Element, Map<string, { source: string; translated: string }>>()
export function getLanguage(): Language {
  const saved = localStorage.getItem('gaze-language')
  if (saved === 'ru' || saved === 'en') return saved
  return navigator.language.toLowerCase().startsWith('en') ? 'en' : 'ru'
}
export function setLanguage(language: Language) { localStorage.setItem('gaze-language', language) }
export function translateText(value: string, language: Language): string {
  if (language === 'ru') return value
  const clean = value.trim()
  let translated = ruToEn[clean]
  if (clean === '. Данные отображаются без изменений.') {
    translated = '. Activity data is shown as recorded.'
  }
  if (!translated) {
    let m = clean.match(/^(\d+) записей на странице$/)
    if (m) translated = `${m[1]} records on this page`
    m = clean.match(/^Показано (\d+) записей$/)
    if (m) translated = `Showing ${m[1]} records`
    m = clean.match(/^(\d+) записей$/)
    if (m) translated = `${m[1]} records`
    m = clean.match(/^(.+) сек$/)
    if (m) translated = `${m[1]} sec`
    m = clean.match(/^(.+) мин(?: (.+) сек)?$/)
    if (m) translated = `${m[1]} min${m[2] ? ` ${m[2]} sec` : ''}`
    m = clean.match(/^до (.+)$/)
    if (m) translated = `until ${m[1]}`
    m = clean.match(/^(\d+) (устройство|устройства|устройств)$/)
    if (m) translated = `${m[1]} devices`
    m = clean.match(/^Последняя активность: (.+)$/)
    if (m) translated = `Last active: ${m[1]}`
    m = clean.match(/^Вход (.+)$/)
    if (m) translated = `Signed in ${m[1]}`
    m = clean.match(/^Истекает (.+)$/)
    if (m) translated = `Expires ${m[1]}`
    m = clean.match(/^Завершить сессию (.+)$/)
    if (m) translated = `End session ${m[1]}`
  }
  if (!translated) return value
  return value.replace(clean, translated)
}

const translatedAttributes = ['aria-label', 'placeholder', 'title']
export function localizeDOM(root: HTMLElement, language: Language) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  let node: Text | null
  while ((node = walker.nextNode() as Text | null)) {
    if (node.parentElement?.closest('script,style')) continue
    const current = node.nodeValue || ''
    const previous = textState.get(node)
    const source = previous && current === previous.translated ? previous.source : current
    const translated = translateText(source, language)
    textState.set(node, { source, translated })
    if (translated !== current) node.nodeValue = translated
  }
  root.querySelectorAll<HTMLElement>('*').forEach(element => {
    let states = attributeState.get(element)
    if (!states) { states = new Map(); attributeState.set(element, states) }
    translatedAttributes.forEach(attribute => {
      const current = element.getAttribute(attribute)
      if (!current) return
      const previous = states!.get(attribute)
      const source = previous && current === previous.translated ? previous.source : current
      const translated = translateText(source, language)
      states!.set(attribute, { source, translated })
      if (translated !== current) element.setAttribute(attribute, translated)
    })
  })
}

export function formatDate(value: string, language: Language, withTime = true) {
  return new Intl.DateTimeFormat(language === 'en' ? 'en-US' : 'ru-RU', withTime
    ? { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }
    : { day: 'numeric', month: 'long', year: 'numeric' }).format(new Date(value))
}
