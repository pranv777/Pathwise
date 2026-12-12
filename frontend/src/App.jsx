import { useEffect, useRef, useState } from 'react'
import { useAuth } from './context/useAuth.js'
import LoginPage from './components/LoginPage.jsx'
import Sidebar from './components/Sidebar.jsx'
import Overview from './components/Overview.jsx'
import JobSearch from './components/JobSearch.jsx'
import MatchScore from './components/MatchScore.jsx'
import LearningRoadmap from './components/LearningRoadmap.jsx'
import InterviewPrep from './components/InterviewPrep.jsx'
import HistoryPanel from './components/HistoryPanel.jsx'
import NextStep from './components/NextStep.jsx'
import SavedJobs from './components/SavedJobs.jsx'
import PlacementCalendar from './components/PlacementCalendar.jsx'
import ServerWakeBanner from './components/ServerWakeBanner.jsx'
import Landing from './components/Landing.jsx'
import AdminApp from './admin/AdminApp.jsx'
import api from './api/client.js'
import { friendlyError } from './utils/errors.js'

function useHash() {
  const [hash, setHash] = useState(() => window.location.hash)
  useEffect(() => {
    const onChange = () => setHash(window.location.hash)
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return hash
}

export default function App() {
  const { user, loading, logout } = useAuth()
  const hash = useHash()

  let content
  if (loading) {
    content = (
      <div className="h-screen flex items-center justify-center text-sm text-muted">Loading…</div>
    )
  } else if (!user) {
    content = hash === '#/signin' ? <LoginPage /> : <Landing />
  } else if (hash.startsWith('#/admin')) {
    // The UI gate is cosmetic; every /api/admin route enforces is_admin server-side.
    content = user.is_admin ? (
      <AdminApp />
    ) : (
      <div className="h-screen flex flex-col items-center justify-center gap-2 text-sm text-muted">
        <p>You don&apos;t have access to the admin dashboard.</p>
        <a className="text-cobalt underline" href="#/">
          Back to Pathwise
        </a>
      </div>
    )
  } else {
    content = <Dashboard key={user.id} user={user} onLogout={logout} />
  }

  return (
    <>
      <ServerWakeBanner />
      {content}
    </>
  )
}

function Dashboard({ user, onLogout }) {
  const sessionIdRef = useRef(
    sessionStorage.getItem('chat_session_id') ||
      (() => {
        const id = crypto.randomUUID()
        sessionStorage.setItem('chat_session_id', id)
        return id
      })(),
  )

  const [activeTab, setActiveTab] = useState('overview')
  const [profile, setProfile] = useState(null)
  const [jobs, setJobs] = useState([])
  const [toolUsed, setToolUsed] = useState('')
  const [selectedJob, setSelectedJob] = useState(null)
  const [match, setMatch] = useState(null)
  const [skillGap, setSkillGap] = useState(null)
  const [roadmap, setRoadmap] = useState(null)
  const [interviewQuestions, setInterviewQuestions] = useState([])
  const [interviewAnswers, setInterviewAnswers] = useState([])
  const [interviewResults, setInterviewResults] = useState([])
  const [error, setError] = useState('')
  const [chatVersion, setChatVersion] = useState(0)
  const [analysisStage, setAnalysisStage] = useState('')
  const [analysisFailed, setAnalysisFailed] = useState(false)
  const analysisRun = useRef(0)
  const [workflow, setWorkflow] = useState(null)
  const [savedRun, setSavedRun] = useState(null)
  const workflowRequest = useRef(null)

  const [resumeLoading, setResumeLoading] = useState(false)
  const [jobSearchLoading, setJobSearchLoading] = useState(false)
  const [matchLoading, setMatchLoading] = useState(false)
  const [roadmapLoading, setRoadmapLoading] = useState(false)
  const [interviewLoading, setInterviewLoading] = useState(false)

  // Restore the saved profile so returning users don't have to re-upload.
  useEffect(() => {
    api
      .getProfile()
      .then((res) => setProfile((current) => current ?? res.data.profile))
      .catch(() => {})
  }, [])

  const [savedJobs, setSavedJobs] = useState([])

  useEffect(() => {
    api
      .savedJobs()
      .then((res) => setSavedJobs(res.data))
      .catch(() => {})
  }, [])

  useEffect(() => {
    let cancelled = false
    const initialRun = analysisRun.current
    api
      .analysisRuns()
      .then((res) => {
        if (!cancelled && analysisRun.current === initialRun)
          setSavedRun(res.data.find((run) => run.status !== 'completed') || null)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [])

  const savedIds = new Set(savedJobs.map((s) => s.job.id))

  const changeTab = (tab) => {
    setError('')
    setActiveTab(tab)
  }

  const handleResumeUpload = async (file) => {
    const res = await api.uploadResume(file) // backend also saves the profile
    setProfile(res.data.profile)
    invalidateAnalysis()
  }

  // Called when the user adds/removes skills in the profile editor.
  const handleProfileChange = (next) => {
    setProfile(next)
    invalidateAnalysis()
    api.saveProfile(next).catch(() => setError('Could not save your profile changes.'))
  }

  const handleDeleteData = async () => {
    await api.deleteMyData()
    setProfile(null)
    setJobs([])
    setToolUsed('')
    setSelectedJob(null)
    setMatch(null)
    setSkillGap(null)
    setRoadmap(null)
    loadInterviewQuestions([])
    setError('')
    setActiveTab('overview')
    setSavedJobs([])
    setSavedRun(null)
    invalidateAnalysis()
    sessionStorage.removeItem(`pathwise-chat-${user.id}`)
    setChatVersion((version) => version + 1)
  }

  const handleJobSearch = async (query, location, jobType) => {
    setJobSearchLoading(true)
    try {
      const res = await api.searchJobs(query, location, 5, jobType)
      setJobs(res.data.jobs)
      setToolUsed(res.data.tool_used)
    } catch (err) {
      setError(friendlyError(err, 'Job search failed.'))
    } finally {
      setJobSearchLoading(false)
    }
  }

  const handleSelectJob = (job) => {
    setSelectedJob(job)
    invalidateAnalysis()
    setActiveTab(profile ? 'match' : 'overview')
    if (!profile) setError('Upload your resume to analyze the selected job.')
  }

  const invalidateAnalysis = () => {
    analysisRun.current += 1
    setMatch(null)
    setSkillGap(null)
    setRoadmap(null)
    setAnalysisStage('')
    setAnalysisFailed(false)
    setMatchLoading(false)
    setWorkflow(null)
    workflowRequest.current = null
  }

  const handleToggleSave = async (job) => {
    const existing = savedJobs.find((s) => s.job.id === job.id)
    try {
      if (existing) {
        await api.removeSavedJob(existing.id)
        setSavedJobs((list) => list.filter((s) => s.id !== existing.id))
      } else {
        const res = await api.saveJob(job)
        setSavedJobs((list) => [res.data, ...list.filter((s) => s.id !== res.data.id)])
      }
    } catch (err) {
      setError(friendlyError(err, 'Could not update your saved jobs.'))
    }
  }

  const handleUpdateSaved = async (id, patch) => {
    const before = savedJobs
    setSavedJobs((list) => list.map((s) => (s.id === id ? { ...s, ...patch } : s))) // optimistic
    try {
      const res = await api.updateSavedJob(id, patch)
      setSavedJobs((list) => list.map((s) => (s.id === id ? res.data : s)))
    } catch (err) {
      setSavedJobs(before)
      setError(friendlyError(err, 'Could not update that job.'))
    }
  }

  const handleRemoveSaved = async (id) => {
    try {
      await api.removeSavedJob(id)
      setSavedJobs((list) => list.filter((s) => s.id !== id))
    } catch (err) {
      setError(friendlyError(err, 'Could not remove that job.'))
    }
  }

  const restoreRun = (p) => {
    invalidateAnalysis()
    setSelectedJob(p.job || null)
    setJobs(p.job ? [p.job] : [])
    setMatch(p.match || null)
    setSkillGap(p.skill_gap || null)
    setRoadmap(p.roadmap || null)
    loadInterviewQuestions(p.interview_questions || [])
    setActiveTab('match')
  }

  const saveSnapshot = (job, parts) => {
    if (!job) return
    api.saveHistory({ job, ...parts }).catch(() => {})
  }

  const applyWorkflow = (run) => {
    setWorkflow(run)
    setMatch(run.match)
    setSkillGap(run.skill_gap)
    setRoadmap(run.roadmap)
    loadInterviewQuestions(run.interview_questions || [])
    setAnalysisFailed(run.status === 'failed')
    const stages = {
      job_analysis: 'Comparing your resume with this job…',
      skill_gaps: 'Identifying and prioritizing skill gaps…',
      learning: 'Building your learning roadmap…',
      interview: 'Preparing interview questions…',
    }
    setAnalysisStage(
      run.status === 'completed'
        ? 'Preparation plan saved'
        : `${run.completed_steps.length} of 4 stages saved. ${stages[run.next_step]}`,
    )
  }

  const restoreWorkflow = (run) => {
    invalidateAnalysis()
    setSelectedJob(run.job)
    setJobs([run.job])
    applyWorkflow(run)
    setActiveTab('match')
  }

  const runPreparationPlan = async (resume = false) => {
    if (!resume && (!profile || !selectedJob)) {
      setError('Upload your resume on the Overview tab before running an analysis.')
      return
    }
    setError('')
    const run = ++analysisRun.current
    const current = () => run === analysisRun.current
    setAnalysisFailed(false)
    if (!resume) {
      setMatch(null)
      setSkillGap(null)
      setRoadmap(null)
      loadInterviewQuestions([])
      setWorkflow(null)
      workflowRequest.current = { run_id: crypto.randomUUID(), profile, job: selectedJob }
    }
    setMatchLoading(true)
    try {
      let saved =
        resume && workflow
          ? (await api.getAnalysisRun(workflow.id)).data
          : (await api.createAnalysisRun(workflowRequest.current)).data
      if (!current()) return
      applyWorkflow(saved)
      for (let step = 0; step < 4 && saved.status !== 'completed'; step += 1) {
        if (saved.status === 'running') {
          setError('This step is still running. Resume shortly to check saved progress.')
          return
        }
        const res = await api.resumeAnalysisRun(saved.id, saved.checkpoint_id)
        if (!current()) return
        saved = res.data
        applyWorkflow(saved)
        if (saved.status === 'failed') {
          setError(saved.error)
          return
        }
      }
    } catch (err) {
      if (!current()) return
      setAnalysisFailed(true)
      setError(friendlyError(err, 'The workflow paused. Resume to recover saved progress.'))
    } finally {
      if (current()) setMatchLoading(false)
    }
  }

  const generateRoadmap = async () => {
    if (!skillGap) return
    setError('')
    setRoadmapLoading(true)
    try {
      const res = await api.learningRoadmap(skillGap.priority_order)
      setRoadmap(res.data)
      saveSnapshot(selectedJob, {
        match,
        skill_gap: skillGap,
        roadmap: res.data,
        interview_questions: interviewQuestions,
      })
    } catch (err) {
      setError(friendlyError(err, 'Roadmap generation failed.'))
    } finally {
      setRoadmapLoading(false)
    }
  }

  const generateInterview = async (role) => {
    setError('')
    setInterviewLoading(true)
    try {
      const res = await api.generateInterview(role, profile)
      loadInterviewQuestions(res.data.questions)
      // Only attach questions to the saved job if they were generated for that role.
      if (selectedJob && role.trim().toLowerCase() === selectedJob.title.toLowerCase()) {
        saveSnapshot(selectedJob, {
          match,
          skill_gap: skillGap,
          roadmap,
          interview_questions: res.data.questions,
        })
      }
    } catch (err) {
      setError(friendlyError(err, 'Question generation failed.'))
    } finally {
      setInterviewLoading(false)
    }
  }

  // New question set => start the answer sheet and scores from scratch.
  const loadInterviewQuestions = (questions) => {
    setInterviewQuestions(questions)
    setInterviewAnswers([])
    setInterviewResults([])
  }

  const handleChat = async (message) => {
    const res = await api.chat(message, profile, sessionIdRef.current)
    return res.data
  }

  // Which sidebar tabs are usable yet, and what to suggest after each stage.
  const ready = { profile: !!profile, job: !!selectedJob, match: !!skillGap }
  const nextStep = {
    overview: ready.profile && {
      done: 'Resume ready',
      next: selectedJob ? 'Analyze selected job' : 'Search jobs',
      to: selectedJob ? 'match' : 'jobs',
    },
    match: ready.match && {
      done: 'Analysis complete',
      next: skillGap.missing_skills.length
        ? roadmap
          ? 'View my roadmap'
          : 'Build my roadmap'
        : 'Practice interview',
      to: skillGap.missing_skills.length ? 'learning' : 'interview',
    },
    learning: roadmap && { done: 'Roadmap ready', next: 'Practice interview', to: 'interview' },
  }[activeTab]

  return (
    <div className="flex flex-col md:flex-row h-dvh overflow-hidden">
      <Sidebar
        active={activeTab}
        onChange={changeTab}
        user={user}
        onLogout={onLogout}
        ready={ready}
      />

      <main className="flex-1 min-h-0 min-w-0 overflow-y-auto">
        <div className="max-w-3xl mx-auto px-4 py-6 sm:px-8 sm:py-10">
          <p className="text-xs text-muted mb-4" role="status">
            {profile
              ? selectedJob
                ? `Preparing for ${selectedJob.title} at ${selectedJob.company}`
                : 'Resume ready · Choose a job to personalize your preparation'
              : 'Browse jobs or upload your resume to get personalized guidance'}
          </p>
          {savedRun && savedRun.id !== workflow?.id && (
            <div className="panel p-4 mb-4 flex flex-wrap items-center justify-between gap-3">
              <p className="text-sm">
                Saved preparation plan for {savedRun.job.title} · {savedRun.completed_steps.length}{' '}
                of 4 stages complete
              </p>
              <button className="btn-secondary" onClick={() => restoreWorkflow(savedRun)}>
                Open saved plan
              </button>
            </div>
          )}
          {error && (
            <div
              role="alert"
              className="mb-6 px-4 py-3 rounded-md bg-signal-red/10 border border-signal-red/20 text-signal-red text-sm"
            >
              {error}
            </div>
          )}

          <div hidden={activeTab !== 'overview'}>
            <Overview
              key={chatVersion}
              chatStorageKey={`pathwise-chat-${user.id}`}
              savedIds={savedIds}
              onSelectJob={handleSelectJob}
              onToggleSave={handleToggleSave}
              profile={profile}
              onResumeUploaded={handleResumeUpload}
              onResumeError={setError}
              onProfileChange={handleProfileChange}
              onDeleteData={handleDeleteData}
              resumeLoading={resumeLoading}
              setResumeLoading={setResumeLoading}
              match={match}
              skillGap={skillGap}
              roadmap={roadmap}
              interviewQuestions={interviewQuestions}
              onChat={handleChat}
              onNavigate={changeTab}
            />
          </div>

          {activeTab === 'jobs' && (
            <JobSearch
              onSearch={handleJobSearch}
              jobs={jobs}
              toolUsed={toolUsed}
              onSelectJob={handleSelectJob}
              selectedJobId={selectedJob?.id}
              loading={jobSearchLoading}
              savedIds={savedIds}
              onToggleSave={handleToggleSave}
            />
          )}

          {activeTab === 'match' && (
            <MatchScore
              job={selectedJob}
              match={match}
              skillGap={skillGap}
              loading={matchLoading}
              onAnalyze={() =>
                runPreparationPlan(Boolean(workflow && workflow.status !== 'completed'))
              }
              onRetry={() => runPreparationPlan(true)}
              actionLabel={
                analysisFailed || (workflow && workflow.status !== 'completed')
                  ? 'Resume preparation plan'
                  : workflow
                    ? 'New preparation plan'
                    : 'Run analysis & preparation'
              }
              workflow={workflow}
              analysisStage={analysisStage}
              analysisFailed={analysisFailed}
            />
          )}

          {activeTab === 'learning' && (
            <LearningRoadmap
              skillGap={skillGap}
              roadmap={roadmap}
              loading={roadmapLoading || matchLoading}
              onGenerate={generateRoadmap}
            />
          )}

          {activeTab === 'interview' && (
            <InterviewPrep
              questions={interviewQuestions}
              loading={interviewLoading || matchLoading}
              onGenerate={generateInterview}
              defaultRole={selectedJob?.title}
              answers={interviewAnswers}
              setAnswers={setInterviewAnswers}
              results={interviewResults}
              setResults={setInterviewResults}
            />
          )}

          {activeTab === 'history' && (
            <HistoryPanel onRestore={restoreRun} onRestoreWorkflow={restoreWorkflow} />
          )}

          {activeTab === 'calendar' && (
            <PlacementCalendar savedIds={savedIds} onToggleSave={handleToggleSave} />
          )}

          {activeTab === 'tracker' && (
            <SavedJobs
              items={savedJobs}
              onUpdate={handleUpdateSaved}
              onRemove={handleRemoveSaved}
              onAnalyze={handleSelectJob}
              onNavigate={changeTab}
            />
          )}

          {nextStep && (
            <NextStep
              done={nextStep.done}
              next={nextStep.next}
              onClick={() => changeTab(nextStep.to)}
            />
          )}
        </div>
      </main>
    </div>
  )
}
