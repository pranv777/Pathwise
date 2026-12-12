import { expect, test } from '@playwright/test'

const USER = { id: 1, email: 'demo@example.com', name: 'Demo User' }
const PROFILE = {
  name: 'Demo User',
  email: 'demo@example.com',
  skills: ['Python', 'FastAPI'],
  education: [],
  projects: ['Built a chatbot'],
  experience: [],
  certifications: [],
}
const JOB = {
  id: 'local-1',
  title: 'Backend Intern',
  company: 'Kestrel Systems',
  location: 'Bengaluru, India',
  description: 'Python and Docker role',
  url: '',
  source: 'local',
}
const MATCH = {
  match_score: 82,
  matched_skills: ['Python'],
  missing_skills: ['Docker'],
  rationale: 'Strong overlap on the core stack.',
}
const GAP = {
  missing_skills: ['Docker'],
  priority_order: ['Docker'],
  explanation: 'Docker is required.',
}

// `authed` is the starting session; sign-in / verify-otp flip it to true.
async function mockApi(page, { authed = true, failSkillGap = false, googleError = false } = {}) {
  const state = { authed, profile: null, run: null, failSkillGap, stages: [] }
  const steps = ['job_analysis', 'skill_gaps', 'learning', 'interview']
  await page.route('https://accounts.google.com/gsi/client', (route) =>
    route.fulfill({
      contentType: 'application/javascript',
      body: `
      let config;
      window.google = { accounts: { id: {
        initialize(value) { config = value; },
        renderButton(element) {
          const button = document.createElement('button');
          button.textContent = 'Continue with Google';
          button.onclick = () => config.callback({ credential: 'signed-google-token' });
          element.appendChild(button);
        },
        disableAutoSelect() {},
      } } };
    `,
    }),
  )
  // Predicate, not a glob: '**/api/**' would also match Vite's /src/api/client.js
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    async (route) => {
      const request = route.request()
      const { pathname } = new URL(request.url())
      const json = (body, status = 200) => route.fulfill({ status, json: body })
      if (pathname.startsWith('/api/analysis-runs/')) {
        if (!state.run) return json({ detail: 'Not found' }, 404)
        if (pathname.endsWith('/resume')) {
          const count = state.run.completed_steps.length
          if (count === 1 && state.failSkillGap) {
            state.failSkillGap = false
            state.run.status = 'failed'
            state.run.error = 'The skill-gap step failed. Resume to retry.'
          } else if (
            count < 4 &&
            request.postDataJSON().checkpoint_id === state.run.checkpoint_id
          ) {
            state.stages.push(steps[count])
            state.run = {
              ...state.run,
              status: count === 3 ? 'completed' : 'ready',
              error: '',
              completed_steps: steps.slice(0, count + 1),
              next_step: steps[count + 1] || null,
              checkpoint_id: `checkpoint-${count + 1}`,
              match: MATCH,
              skill_gap: count >= 1 ? GAP : null,
              roadmap:
                count >= 2
                  ? {
                      roadmap: [
                        { skill: 'Docker', resources: ['Docker docs'], estimated_weeks: 2 },
                      ],
                      total_estimated_weeks: 2,
                    }
                  : null,
              interview_questions:
                count >= 3
                  ? [
                      {
                        question: 'What is a container?',
                        category: 'technical',
                        answer: 'An isolated process',
                      },
                    ]
                  : [],
            }
          }
        }
        return json(state.run)
      }
      switch (pathname) {
        case '/api/auth/me':
          return state.authed ? json(USER) : json({ detail: 'Not authenticated.' }, 401)
        case '/api/auth/google/config':
          return json({ client_id: 'test.apps.googleusercontent.com', nonce: 'test-nonce' })
        case '/api/auth/google':
          if (googleError) return json({ detail: 'Google sign-in could not be verified.' }, 401)
          state.authed = true
          return json({ user: USER })
        case '/api/auth/logout':
          state.authed = false
          return json({ status: 'logged out' })
        case '/api/resume/upload':
          state.profile = PROFILE
          return json({ profile: PROFILE, summary: 'Extracted 2 skills.' })
        case '/api/analysis-runs':
          if (request.method() === 'POST') {
            state.run = {
              id: request.postDataJSON().run_id,
              job: JOB,
              status: 'ready',
              completed_steps: [],
              checkpoint_id: null,
              next_step: steps[0],
              match: null,
              skill_gap: null,
              roadmap: null,
              interview_questions: [],
              error: '',
              updated_at: '2026-12-12T00:00:00Z',
            }
            return json(state.run, 201)
          }
          return json(state.run ? [state.run] : [])
        case '/api/jobs/search':
          return json({ jobs: [JOB], tool_used: 'local_fallback' })
        case '/api/matching/score':
          return json(MATCH)
        case '/api/skills/gap':
          return json(GAP)
        case '/api/chat':
          return json({ reply: 'I found a matching role.', jobs: [JOB] })
        case '/api/history/snapshot':
          return json({ status: 'saved' })
        case '/api/profile':
          return json({ profile: state.profile })
        case '/api/history':
          return json([])
        case '/api/saved-jobs':
          return json([])
        case '/api/campus/drives':
          return json([])
        default:
          return json({ detail: `unmocked ${pathname}` }, 404)
      }
    },
  )
  return state
}

test.describe('authentication', () => {
  test('offers Google as the only sign-in method', async ({ page }) => {
    await mockApi(page, { authed: false })
    await page.goto('/#/signin')
    await expect(page.getByRole('button', { name: 'Continue with Google' })).toBeVisible()
    await expect(page.getByLabel('Email', { exact: true })).toHaveCount(0)
    await expect(page.getByLabel('Password', { exact: true })).toHaveCount(0)
    await expect(page.getByText('Forgot password?')).toHaveCount(0)
  })

  test('signs in with Google and opens the dashboard', async ({ page }) => {
    await mockApi(page, { authed: false })
    await page.goto('/#/signin')
    await page.getByRole('button', { name: 'Continue with Google' }).click()
    await expect(page.getByText('Demo User')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Job Search' })).toBeVisible()
  })

  test('shows Google verification errors', async ({ page }) => {
    await mockApi(page, { authed: false, googleError: true })
    await page.goto('/#/signin')
    await page.getByRole('button', { name: 'Continue with Google' }).click()
    await expect(page.getByRole('alert')).toContainText('Google sign-in could not be verified.')
    await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible()
  })

  test('logs out', async ({ page }) => {
    await mockApi(page)
    await page.goto('/')
    await page.getByTitle('Log out').click()
    await expect(page.getByRole('link', { name: 'Sign in' }).first()).toBeVisible()
  })

  test('logged-out users land on the homepage and can reach sign in', async ({ page }) => {
    await mockApi(page, { authed: false })
    await page.goto('/')
    await expect(page.getByRole('link', { name: 'Documentation' }).first()).toBeVisible()
    await page.getByRole('link', { name: 'Sign in' }).first().click()
    await expect(page.getByText(/sign in with Google/i)).toBeVisible()
  })
})

test.describe('dashboard', () => {
  test('allows browsing jobs while personalized features require a resume', async ({ page }) => {
    await mockApi(page)
    await page.goto('/')
    await expect(page.getByRole('button', { name: 'Job Search' })).toBeEnabled()
    await expect(page.getByRole('button', { name: 'Interview Prep' })).toBeDisabled()
    await expect(page.getByRole('button', { name: 'Match & Skill Gap' })).toBeDisabled()
  })

  test('keeps actionable chat results across navigation and refresh', async ({ page }) => {
    await mockApi(page)
    await page.goto('/')
    await page.getByPlaceholder('Ask a question…').fill('find python jobs')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByText('I found a matching role.')).toBeVisible()
    await page.getByRole('button', { name: 'Job Search' }).click()
    await page.getByRole('button', { name: 'Overview', exact: true }).click()
    await expect(page.getByText('I found a matching role.')).toBeVisible()
    await page.reload()
    await expect(page.getByText('I found a matching role.')).toBeVisible()
    await page.getByRole('button', { name: 'Analyze this job' }).click()
    await expect(page.getByRole('alert')).toHaveText(
      'Upload your resume to analyze the selected job.',
    )
  })

  test('supports browsing and selecting a job on a phone', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await mockApi(page)
    await page.goto('/')
    await page.getByRole('button', { name: 'Job Search' }).click()
    await page.getByPlaceholder(/backend engineer intern/i).fill('python')
    await page.getByRole('button', { name: 'Search', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Analyze this job' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
    await page.getByRole('button', { name: 'Analyze this job' }).click()
    await expect(page.getByRole('alert')).toBeVisible()
  })

  test('upload resume, search a job, run the match analysis', async ({ page }) => {
    await mockApi(page)
    await page.goto('/')

    await page.setInputFiles('input[type=file]', {
      name: 'resume.pdf',
      mimeType: 'application/pdf',
      buffer: Buffer.from('%PDF-1.4 fake'),
    })
    await expect(page.getByText('Profile saved')).toBeVisible()

    await page.getByRole('button', { name: 'Job Search' }).click()
    await page.getByPlaceholder(/backend engineer intern/i).fill('backend intern')
    await page.getByRole('button', { name: 'Search', exact: true }).click()
    await expect(page.getByText('Kestrel Systems')).toBeVisible()

    await page.getByRole('button', { name: 'Analyze this job' }).click()
    await page.getByRole('button', { name: 'Run analysis & preparation' }).click()

    await expect(page.getByRole('img', { name: 'Match score 82 out of 100' })).toBeVisible()
    await expect(page.getByText('Missing skills')).toBeVisible()
    await expect(page.getByText('Docker', { exact: true }).first()).toBeVisible()
    await expect(page.getByText('Preparation plan saved')).toBeVisible()
  })

  test('resumes a failed preparation plan after a refresh', async ({ page }) => {
    const state = await mockApi(page, { failSkillGap: true })
    await page.goto('/')
    await page.setInputFiles('input[type=file]', {
      name: 'resume.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('Python developer'),
    })
    await expect(page.getByText('Profile saved')).toBeVisible()
    await page.getByRole('button', { name: 'Job Search' }).click()
    await page.getByPlaceholder(/backend engineer intern/i).fill('python')
    await page.getByRole('button', { name: 'Search', exact: true }).click()
    await page.getByRole('button', { name: 'Analyze this job' }).click()
    await page.getByRole('button', { name: 'Run analysis & preparation' }).click()
    await expect(page.getByRole('alert')).toContainText('skill-gap step failed')
    await page.reload()
    await page.getByRole('button', { name: 'Open saved plan' }).click()
    await page.getByRole('button', { name: 'Resume preparation plan' }).click()
    await expect(page.getByText('Preparation plan saved')).toBeVisible()
    expect(state.stages).toEqual(['job_analysis', 'skill_gaps', 'learning', 'interview'])
    await page.getByRole('button', { name: 'Learning Roadmap', exact: true }).click()
    await expect(page.getByText('· Docker docs')).toBeVisible()
    await page.getByRole('button', { name: 'Interview Prep', exact: true }).click()
    await expect(page.getByText('What is a container?')).toBeVisible()
  })
})
