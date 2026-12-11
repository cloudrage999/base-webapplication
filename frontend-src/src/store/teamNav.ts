import { create } from 'zustand'

export type TeamSub = 'overview' | 'chat' | 'groups' | 'shared' | 'discussions' | 'tasks' | 'inbox' | 'library' | 'profile' | 'backup' | 'storage'
/** Which Team workspace section is open. Lives in a store so the top-bar username can open "My profile" directly. */
export const useTeamNav = create<{ sub: TeamSub; setSub: (s: TeamSub) => void }>((set) => ({ sub: 'overview', setSub: (sub) => set({ sub }) }))
