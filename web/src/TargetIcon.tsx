import { AppWindow, Globe2 } from 'lucide-react'
import type { Activity } from './api'

type Kind = Activity['target_type']
type SymbolName = 'chrome' | 'code' | 'telegram'

const apps = new Map<string, SymbolName>([
  ['chrome.exe', 'chrome'], ['com.android.chrome', 'chrome'],
  ['code.exe', 'code'], ['telegram.exe', 'telegram'], ['org.telegram.messenger', 'telegram'],
])
const sites = new Map<string, SymbolName>([
  ['web.telegram.org', 'telegram'], ['telegram.org', 'telegram'], ['t.me', 'telegram'],
  ['vscode.dev', 'code'], ['code.visualstudio.com', 'code'],
])

// Only exact identifiers select artwork. Never fetch a favicon or build a URL from activity.
export function TargetIcon({kind, name}: {kind: Kind; name: string}) {
  const symbol = (kind === 'website' ? sites : apps).get(name.toLowerCase())
  if (!symbol) {
    const Icon = kind === 'website' ? Globe2 : AppWindow
    return <Icon className="activity-icon" size={16} aria-hidden="true"/>
  }
  return <svg className="activity-icon" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" data-icon={symbol}>
    {symbol === 'chrome' && <>
      <circle cx="12" cy="12" r="11" fill="#34a853"/>
      <path d="M2.47 6.5a11 11 0 0 1 19.06 0H12v15.5Z" fill="#ea4335"/>
      <path d="M12 6.5h9.53A11 11 0 0 1 12 23l4.76-8.25Z" fill="#fbbc04"/>
      <circle cx="12" cy="12" r="5" fill="#4285f4" stroke="white" strokeWidth="1.3"/>
    </>}
    {symbol === 'code' && <>
      <path fill="#1689d5" d="M1 7l3-2 17 13-4 5L1 9z"/>
      <path fill="#29a9f5" d="M1 15L17 1l5 3L4 19l-3-2z"/>
      <path fill="#057acc" d="M17 1l6 3v16l-6 3z"/>
    </>}
    {symbol === 'telegram' && <>
      <circle cx="12" cy="12" r="11.5" fill="#239edb"/>
      <path fill="white" d="M4.6 11.6l14-5.5-2.4 12.3-6.1-4.6 5.7-5-7.5 4.1z"/>
    </>}
  </svg>
}
