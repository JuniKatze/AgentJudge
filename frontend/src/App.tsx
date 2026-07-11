import { Routes, Route } from 'react-router-dom'
import Layout from './components/Layout'
import Overview from './pages/Overview'
import HostList from './pages/HostList'
import HostDetail from './pages/HostDetail'
import Traffic from './pages/Traffic'
import Govern from './pages/Govern'
import Skills from './pages/Skills'
import Audit from './pages/Audit'

export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Overview />} />
        <Route path="/hosts" element={<HostList />} />
        <Route path="/hosts/:id" element={<HostDetail />} />
        <Route path="/hosts/:id/govern" element={<Govern />} />
        <Route path="/traffic" element={<Traffic />} />
        <Route path="/skills" element={<Skills />} />
        <Route path="/audit" element={<Audit />} />
        <Route path="/rules" element={<Govern />} />
      </Routes>
    </Layout>
  )
}
