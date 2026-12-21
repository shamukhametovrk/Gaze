import { render } from '@testing-library/react'
import { expect, it } from 'vitest'
import { TargetIcon } from './TargetIcon'

it('matches only local artwork for the specified object type', () => {
  const {container, rerender} = render(<TargetIcon kind="application" name="Chrome.exe"/>)
  const icon = () => container.querySelector('svg')!
  expect(icon().dataset.icon).toBe('chrome')
  rerender(<TargetIcon kind="application" name="org.telegram.messenger"/>)
  expect(icon().dataset.icon).toBe('telegram')
  rerender(<TargetIcon kind="website" name="vscode.dev"/>)
  expect(icon().dataset.icon).toBe('code')
  rerender(<TargetIcon kind="website" name="chrome.exe"/>)
  expect(icon()).toHaveClass('lucide-earth')
  rerender(<TargetIcon kind="application" name="unknown.exe"/>)
  expect(icon()).toHaveClass('lucide-app-window')
  expect(container.querySelector('img, image, use')).toBeNull()
})
