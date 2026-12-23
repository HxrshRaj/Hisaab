/**
 * Decides which screen a link from outside opens. The browser returns to hisaab://oauth after
 * sign-in; the sign-in screen is waiting for that link and reads the result itself, so stay there.
 */
export function redirectSystemPath({ path }: { path: string; initial: boolean }): string {
  return /(^|\/)oauth(\?|#|$)/.test(path) ? '/sign-in' : path;
}
