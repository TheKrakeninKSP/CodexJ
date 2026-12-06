import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export type ContentWidth = 'Narrow' | 'Medium' | 'Wide' | 'Full'

export const CONTENT_WIDTH_MAP: Record<ContentWidth, string> = {
  Narrow: '600px',
  Medium: '800px',
  Wide: '1100px',
  Full: '100%',
}

interface EditorPrefsState {
  contentWidth: ContentWidth
  stickyToolbar: boolean
  /** Keep an entry's media playing in the mini player after navigating away */
  continuePlayback: boolean
  setContentWidth: (w: ContentWidth) => void
  setStickyToolbar: (v: boolean) => void
  setContinuePlayback: (v: boolean) => void
}

export const useEditorPrefsStore = create<EditorPrefsState>()(
  persist(
    (set) => ({
      contentWidth: 'Medium',
      stickyToolbar: false,
      continuePlayback: true,
      setContentWidth: (w) => set({ contentWidth: w }),
      setStickyToolbar: (v) => set({ stickyToolbar: v }),
      setContinuePlayback: (v) => set({ continuePlayback: v }),
    }),
    { name: 'codexj-editor-prefs' },
  ),
)
