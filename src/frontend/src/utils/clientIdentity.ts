// Identifies this page load as an editing client, for entry checkouts.

function randomId(): string {
  // getRandomValues works over plain-http LAN access too, unlike crypto.randomUUID.
  const bytes = new Uint8Array(16)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

/** One id per page load, deliberately not persisted: "Duplicate tab" copies
 *  sessionStorage, and the copy must count as a different client. */
export const CLIENT_ID = randomId()

/** A human-readable name for this client, e.g. "Firefox on Android", shown to
 *  other clients that find the entry checked out. */
export function describeClient(ua: string = navigator.userAgent): string {
  if ((window as { pywebview?: unknown }).pywebview) return 'CodexJ desktop app'
  const browser =
    /Edg\//.test(ua) ? 'Edge'
      : /OPR\//.test(ua) ? 'Opera'
        : /Firefox\//.test(ua) ? 'Firefox'
          : /Chrome\//.test(ua) ? 'Chrome'
            : /Safari\//.test(ua) ? 'Safari'
              : 'A browser'
  const os =
    /Android/.test(ua) ? 'Android'
      : /iPhone|iPad|iPod/.test(ua) ? 'iOS'
        : /Windows/.test(ua) ? 'Windows'
          : /Mac OS X/.test(ua) ? 'macOS'
            : /Linux/.test(ua) ? 'Linux'
              : 'another device'
  return `${browser} on ${os}`
}
