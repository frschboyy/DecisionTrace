import { Route, Routes } from 'react-router-dom'
import { InspectorProvider } from './components/inspector-context'
import { Shell } from './components/Shell'
import { ToastProvider } from './components/toast'
import { Empty } from './components/ui'
import DecisionsPage from './pages/Decisions'
import GraphPage from './pages/Graph'
import HistoryPage from './pages/History'
import ImpactPage from './pages/Impact'
import OverviewPage from './pages/Overview'
import ReviewsPage from './pages/Reviews'
import SourcesPage from './pages/Sources'

export default function App() {
  return (
    <ToastProvider>
      <InspectorProvider>
        <Shell>
          <Routes>
            <Route path="/" element={<OverviewPage />} />
            <Route path="/decisions/:id?" element={<DecisionsPage />} />
            <Route path="/graph/:id?" element={<GraphPage />} />
            <Route path="/impact/:id?" element={<ImpactPage />} />
            <Route path="/reviews/:id?" element={<ReviewsPage />} />
            <Route path="/sources/:id?" element={<SourcesPage />} />
            <Route path="/history" element={<HistoryPage />} />
            <Route path="*" element={<Empty title="Page not found" className="h-full">This route does not exist. Use the sidebar to navigate.</Empty>} />
          </Routes>
        </Shell>
      </InspectorProvider>
    </ToastProvider>
  )
}
