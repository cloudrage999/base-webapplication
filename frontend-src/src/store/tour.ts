import { create } from 'zustand'

interface TourState { open: boolean; start: () => void; stop: () => void }
export const useTourStore = create<TourState>((set) => ({ open: false, start: () => set({ open: true }), stop: () => set({ open: false }) }))
