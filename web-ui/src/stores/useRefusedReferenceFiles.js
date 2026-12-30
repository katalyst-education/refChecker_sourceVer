import { create } from 'zustand'

/** Reference files the server refused while a check started, until its page has shown them. */
export const useRefusedReferenceFiles = create(set => ({
  byCheck: {},
  report: (checkId, files) => set(state => ({ byCheck: { ...state.byCheck, [checkId]: files } })),
  dismiss: checkId => set(state => ({ byCheck: Object.fromEntries(Object.entries(state.byCheck).filter(([id]) => id !== String(checkId))) })),
}))
