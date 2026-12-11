import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { MyDataSection } from '@/components/personalize/MyData'
import { useAuthStore } from '@/store/auth'

/** Your own copy of your work (moved here from Personalise): download it, or restore it on this or another installation. */
export function BackupPane() {
  const userId = useAuthStore((s) => s.userId)
  return (
    <Card><CardContent>
      <SectionPill color="teal">My data - backup &amp; restore</SectionPill>
      <MyDataSection userId={userId} />
    </CardContent></Card>
  )
}
