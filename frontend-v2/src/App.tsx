import { Routes, Route } from 'react-router-dom'
import Layout from './components/Layout'
import Overview from './pages/Overview'
import HostList from './pages/HostList'
import HostDetail from './pages/HostDetail'
import Traffic from './pages/Traffic'

export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Overview />} />
        <Route path="/hosts" element={<HostList />} />
        <Route path="/hosts/:id" element={<HostDetail />} />
        <Route path="/traffic" element={<Traffic />} />
      </Routes>
    </Layout>
  )
}
