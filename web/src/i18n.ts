export type Language = 'ru' | 'en'

const ruToEn: Record<string, string> = {
  'Загружаем Gaze': 'Loading Gaze',
  'История': 'History',
  'Устройства': 'Devices',
  'Безопасность': 'Security',
  'Выйти': 'Sign out',
  'Выходим…': 'Signing out…',
  'История активности': 'Activity history',
  'Обновить': 'Refresh',
  'Закрыть': 'Close',
  'Показать пароль': 'Show password',
  'Скрыть пароль': 'Hide password',
  'С возвращением': 'Welcome back',
  'Пароль': 'Password',
  'Введите пароль': 'Enter your password',
  'Входим…': 'Signing in…',
  'Войти в Gaze': 'Sign in to Gaze',
  'Сбросить': 'Reset',
  'Начало периода': 'From',
  'Конец периода': 'To',
  'Все устройства': 'All devices',
  'Браузер': 'Browser',
  'Приложение или сайт': 'App or website',
  'Например, github.com': 'For example, github.com',
  'Показать историю': 'Show history',
  'Активность': 'Activity',
  'Начало периода должно быть раньше окончания.': 'The start of the period must be before its end.',
  'Загружаем историю…': 'Loading activity…',
  'Ошибка загрузки': 'Could not load activity',
  'Повторить': 'Try again',
  'Нет данных': 'No activity found',
  'Сбросить фильтры': 'Clear filters',
  'ПРИЛОЖЕНИЕ / САЙТ': 'APP / WEBSITE',
  'УСТРОЙСТВО': 'DEVICE',
  'ВРЕМЯ': 'TIME',
  'ДЛИТЕЛЬНОСТЬ': 'DURATION',
  'Веб-сайт': 'Website',
  'Приложение': 'Application',
  'до': 'until',
  'сек': 'sec',
  'мин': 'min',
  'Следующая страница': 'Next page',
  'Нет подключённых устройств': 'No connected devices',
  'Последняя активность:': 'Last active:',
  'Вход': 'Signed in',
  'Отмена': 'Cancel',
  'Изменить пароль': 'Change password',
  'Текущий пароль': 'Current password',
  'Новый пароль': 'New password',
  'Повторите новый пароль': 'Confirm new password',
  'От 15 до 128 символов': '15 to 128 characters',
  'Продолжить': 'Continue',
  'Проверяем…': 'Checking…',
  'Нет': 'No',
  'Да': 'Yes',
  'Сохраняем…': 'Saving…',
  'Я': 'Me',
  'Разделы': 'Sections',
  'Новый пароль должен содержать от 15 до 128 символов.': 'The new password must be 15 to 128 characters long.',
  'Новые пароли не совпадают.': 'The new passwords do not match.',
  'Ошибка подключения': 'Connection error',
  'Ошибка подключения. Выход не подтверждён.': 'Connection error. Sign out was not confirmed.',
  'Переименовать': 'Rename',
  'Введите имя длиной до 80 символов': 'Enter a name of up to 80 characters',
  'Имя уже используется': 'Name already in use',
  'Вы вышли из Gaze': 'You signed out of Gaze',
  'Не удалось создать резервную копию.': 'Could not create a backup.',
  'Фильтры': 'Filters',
  'Устройство': 'Device',
  'Проверьте подключение.': 'Check your connection.',
  'Измените период или фильтры.': 'Change the dates or filters.',
  'Имя устройства': 'Device name',
  'Устройство отключено': 'Device disconnected',
  'Все устройства отключены': 'All devices disconnected',
  'Выйти на всех устройствах?': 'Sign out on all devices?',
  'Неотправленные записи удалятся. На сайте вы останетесь в аккаунте.': 'Unsent activity will be deleted. You will stay signed in on the website.',
  'Выйти везде после смены пароля?': 'Sign out everywhere after changing your password?',
  'Неотправленные записи удалятся. Понадобится снова войти на устройствах и на сайте.': 'Unsent activity will be deleted. Sign in again on your devices and the website.',
  'Выйти на всех устройствах': 'Sign out on all devices',
  'При выходе с устройства его неотправленные записи удалятся.': 'Signing out on a device deletes its unsent activity.',
  'Войдите в Gaze на телефоне или компьютере.': 'Sign in to Gaze on your phone or computer.',
  'Пароль изменён.': 'Password changed.',
  'Пароль изменён. Войдите снова.': 'Password changed. Sign in again.',
  'Все типы': 'All types',
  'Тип устройства': 'Device type',
  'Доступ до': 'Access until',
  'Записей:': 'Records:',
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
  if (!translated) {
    let m = clean.match(/^(.+) сек$/)
    if (m) translated = `${m[1]} sec`
    m = clean.match(/^(.+) мин(?: (.+) сек)?$/)
    if (m) translated = `${m[1]} min${m[2] ? ` ${m[2]} sec` : ''}`
    m = clean.match(/^до (.+)$/)
    if (m) translated = `until ${m[1]}`
    m = clean.match(/^Последняя активность: (.+)$/)
    if (m) translated = `Last active: ${m[1]}`
    m = clean.match(/^Вход (.+)$/)
    if (m) translated = `Signed in ${m[1]}`
    m = clean.match(/^Доступ до (.+)$/)
    if (m) translated = `Access until ${m[1]}`
    m = clean.match(/^Выйти на устройстве «(.+)»$/)
    if (m) translated = `Sign out on “${m[1]}”`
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
