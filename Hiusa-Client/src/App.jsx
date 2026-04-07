import { useEffect, useMemo, useRef, useState } from 'react'
import './App.css'

function App() {
  const [students, setStudents] = useState([])
  const [attendance, setAttendance] = useState([])
  const [isLoading, setIsLoading] = useState(false)
  const [statusText, setStatusText] = useState('Ready')
  const [selectedStudent, setSelectedStudent] = useState('')
  const [scanState, setScanState] = useState({ detected: false, hint: '' })
  const [pendingMatch, setPendingMatch] = useState(null)
  const [cameraActive, setCameraActive] = useState(false)
  const [enrollProgress, setEnrollProgress] = useState(null) // null | { elapsed, total, paused, mode }
  const [formData, setFormData] = useState({
    student_id: '',
    student_name: '',
    course: '',
  })

  const videoRef = useRef(null)
  const streamRef = useRef(null)
  const canvasRef = useRef(null)
  const faceDetectedRef = useRef(false)

  const pendingStudents = useMemo(
    () => students.filter((student) => !student.has_face_data),
    [students],
  )

  useEffect(() => {
    Promise.all([loadStudents(), loadAttendance()]).catch(() =>
      setStatusText('Unable to load data.'),
    )
    return () => stopCamera()
  }, [])

  useEffect(() => {
    if (!cameraActive) return

    const detectInterval = setInterval(async () => {
      const shot = captureFrame()
      if (!shot) return
      try {
        const res = await fetch('/api/attendance/detect', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ image_b64: shot }),
        })
        const data = await res.json().catch(() => ({}))
        const detected = !!data.face_detected
        faceDetectedRef.current = detected
        setScanState({ detected, hint: data.hint || '' })
      } catch {
        // ignore polling errors
      }
    }, 700)

    return () => clearInterval(detectInterval)
  }, [cameraActive])

  async function startCamera() {
    if (streamRef.current) return // already on
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: 640, height: 480 },
      audio: false,
    })

    streamRef.current = stream
    if (videoRef.current) {
      videoRef.current.srcObject = stream
      await new Promise((resolve) => {
        videoRef.current.onloadedmetadata = resolve
        setTimeout(resolve, 2000)
      })
    }
    setCameraActive(true)
  }

  function stopCamera() {
    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) {
        track.stop()
      }
      streamRef.current = null
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null
    }
    faceDetectedRef.current = false
    setCameraActive(false)
    setScanState({ detected: false, hint: '' })
  }

  async function apiRequest(path, options = {}) {
    const response = await fetch(path, {
      headers: {
        'Content-Type': 'application/json',
      },
      ...options,
    })

    const payload = await response.json().catch(() => ({}))
    if (!response.ok) {
      const details = payload.python_error?.detail || payload.python_error || payload.errors || payload.detail
      let message = payload.message || 'Request failed.'

      if (typeof details === 'string') {
        message = `${message} ${details}`
      }

      if (details && typeof details === 'object') {
        message = `${message} ${JSON.stringify(details)}`
      }

      throw new Error(message)
    }

    return payload
  }

  async function loadStudents() {
    const data = await apiRequest('/api/attendance/students')
    setStudents(data.students || [])
  }

  async function loadAttendance() {
    const data = await apiRequest('/api/attendance/logs')
    setAttendance(data.attendance || [])
  }

  function captureFrame() {
    const video = videoRef.current
    const canvas = canvasRef.current
    if (!video || !canvas || video.videoWidth === 0 || video.videoHeight === 0) {
      return null
    }

    canvas.width = video.videoWidth
    canvas.height = video.videoHeight

    const ctx = canvas.getContext('2d')
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height)

    return canvas.toDataURL('image/jpeg', 0.9)
  }

  function delay(ms) {
    return new Promise((resolve) => {
      setTimeout(resolve, ms)
    })
  }

  function getGuidedInstruction(mode, ratio) {
    if (mode === 'enroll') {
      if (ratio < 0.2) return 'Keep your face centered.'
      if (ratio < 0.4) return 'Turn your face slightly left.'
      if (ratio < 0.6) return 'Turn your face slightly right.'
      if (ratio < 0.8) return 'Lift your chin a little.'
      return 'Lower your chin a little.'
    }

    if (ratio < 0.5) return 'Hold still and face the camera.'
    return 'Keep still for final verification.'
  }

  async function collectFrames(durationMs = 12000, intervalMs = 250, mode = 'enroll') {
    const frames = []
    const maxWallClockMs = durationMs * 3
    const wallStart = Date.now()
    let detectedMs = 0
    const total = Math.ceil(durationMs / 1000)
    setEnrollProgress({ elapsed: 0, total, paused: false, mode })

    while (detectedMs < durationMs) {
      if (Date.now() - wallStart > maxWallClockMs) {
        break
      }

      const shot = captureFrame()
      const faceDetected = faceDetectedRef.current

      if (shot && faceDetected) {
        frames.push(shot)
        detectedMs += intervalMs
      }

      const elapsed = Math.min(total, Math.floor(detectedMs / 1000))
      const ratio = total > 0 ? elapsed / total : 0
      const guide = getGuidedInstruction(mode, ratio)

      if (faceDetected) {
        setStatusText(`${guide} Capturing... ${total - elapsed}s remaining.`)
      } else {
        setStatusText('Paused: no face detected. Position your face inside the square.')
      }

      setEnrollProgress({ elapsed, total, paused: !faceDetected, mode })
      await delay(intervalMs)
    }

    setEnrollProgress(null)
    return frames
  }

  async function handleCreateStudent(event) {
    event.preventDefault()
    setIsLoading(true)
    setStatusText('Creating student record...')

    try {
      await apiRequest('/api/attendance/students', {
        method: 'POST',
        body: JSON.stringify(formData),
      })

      setFormData({ student_id: '', student_name: '', course: '' })
      setStatusText('Student added. Face enrollment still pending.')
      await loadStudents()
    } catch (error) {
      setStatusText(error.message)
    } finally {
      setIsLoading(false)
    }
  }

  async function handleEnrollFace() {
    if (!selectedStudent) {
      setStatusText('Select a student first.')
      return
    }

    setIsLoading(true)
    setStatusText('Starting camera...')

    try {
      await startCamera()
      await delay(800)
      setStatusText('Look directly at the camera. Capture starts when your face is detected.')

      // Capture 18 effective seconds of detected-face frames for better enrollment quality.
      const frames = await collectFrames(18000, 250, 'enroll')
      if (frames.length < 5) {
        throw new Error('Not enough camera frames captured.')
      }

      setStatusText(`Saving ${frames.length} frames...`)
      await apiRequest(`/api/attendance/students/${selectedStudent}/enroll-face`, {
        method: 'POST',
        body: JSON.stringify({ frames }),
      })

      setStatusText('Face enrollment complete.')
      await loadStudents()
    } catch (error) {
      setStatusText(error.message)
    } finally {
      stopCamera()
      setIsLoading(false)
    }
  }

  async function handleCheckAttendance() {
    setIsLoading(true)
    setStatusText('Starting camera...')

    try {
      await startCamera()
      await delay(800)
      setStatusText('Hold still — scan timer starts only when a face is detected...')

      // Capture 6 effective seconds with pause-on-no-face for more reliable recognition.
      const frames = await collectFrames(6000, 250, 'attendance')

      if (frames.length === 0) throw new Error('Unable to capture frames from camera.')

      setStatusText(`Analysing ${frames.length} frames...`)
      const result = await apiRequest('/api/attendance/preview-batch', {
        method: 'POST',
        body: JSON.stringify({ frames, match_threshold: 0.8 }),
      })

      if (!result.recognized) {
        setStatusText(result.message || 'No confident match.')
        stopCamera()
        return
      }

      // Show confirmation dialog — keep camera on so user can see themselves
      setPendingMatch(result)
      setStatusText('Is this you?')
    } catch (error) {
      setStatusText(error.message)
      stopCamera()
    } finally {
      setIsLoading(false)
    }
  }

  async function handleClearFaceData(student) {
    const ok = window.confirm(`Remove face data for ${student.student_name}?`)
    if (!ok) return

    setIsLoading(true)
    setStatusText(`Removing face data for ${student.student_name}...`)

    try {
      await apiRequest(`/api/attendance/students/${student.student_id}/face-data`, {
        method: 'DELETE',
      })
      setStatusText(`Face data removed for ${student.student_name}.`)
      await loadStudents()
    } catch (error) {
      setStatusText(error.message)
    } finally {
      setIsLoading(false)
    }
  }

  async function handleConfirmAttendance() {
    if (!pendingMatch) return
    setIsLoading(true)
    setStatusText('Marking attendance...')

    try {
      const result = await apiRequest('/api/attendance/confirm', {
        method: 'POST',
        body: JSON.stringify({
          student_id: pendingMatch.student.student_id,
          score: pendingMatch.score,
          recognized_at: pendingMatch.recognized_at,
        }),
      })

      setStatusText(`Attendance marked for ${result.student.student_name}`)
      await loadAttendance()
    } catch (error) {
      setStatusText(error.message)
    } finally {
      setPendingMatch(null)
      stopCamera()
      setIsLoading(false)
    }
  }

  function handleDenyAttendance() {
    setPendingMatch(null)
    stopCamera()
    setStatusText('Cancelled — face not confirmed.')
  }

  return (
    <main className="page">
      <header className="hero">
        <p className="eyebrow">Hiusa Attendance</p>
        <h1>Face Attendance Checker</h1>
        <p className="subtitle">
          Step 1: add students without face data. Step 2: enroll their face profile. Step 3: check attendance.
        </p>
      </header>

      <section className="grid">
        <article className="card">
          <h2>Live Camera</h2>
          <div className="camera-wrap">
            <video ref={videoRef} className={`camera${cameraActive ? '' : ' hidden'}`} autoPlay playsInline muted />
            {!cameraActive && <div className="camera-placeholder">Camera off</div>}
            {cameraActive && (
              <div className={`scan-badge ${scanState.detected ? 'detected' : 'absent'}`}>
                <span className="scan-dot" />
                {scanState.detected ? 'Face detected' : 'No face'}
              </div>
            )}
            {cameraActive && <div className="face-guide" />}
          </div>
          {cameraActive && scanState.hint && <p className="scan-hint">{scanState.hint}</p>}
          {enrollProgress && (
            <div className="enroll-progress">
              <div
                className="enroll-bar"
                style={{ width: `${Math.round((enrollProgress.elapsed / enrollProgress.total) * 100)}%` }}
              />
              <span className="enroll-label">
                {enrollProgress.elapsed < enrollProgress.total
                  ? `${enrollProgress.mode === 'enroll' ? 'Enroll' : 'Scan'} ${enrollProgress.total - enrollProgress.elapsed}s remaining${enrollProgress.paused ? ' (paused)' : ''}`
                  : 'Processing...'}
              </span>
            </div>
          )}
          <canvas ref={canvasRef} className="hidden" />
          <div className="actions">
            <button onClick={handleCheckAttendance} disabled={isLoading}>Check Attendance</button>
            <button onClick={handleEnrollFace} disabled={isLoading || pendingStudents.length === 0}>Enroll Face</button>
          </div>
          <p className="status">{statusText}</p>
        </article>

        <article className="card">
          <h2>Add Student (No Face Yet)</h2>
          <form className="form" onSubmit={handleCreateStudent}>
            <label>
              Student ID
              <input
                value={formData.student_id}
                onChange={(event) =>
                  setFormData((previous) => ({ ...previous, student_id: event.target.value }))
                }
                placeholder="2026-0001"
                required
              />
            </label>
            <label>
              Name
              <input
                value={formData.student_name}
                onChange={(event) =>
                  setFormData((previous) => ({ ...previous, student_name: event.target.value }))
                }
                placeholder="Juan Dela Cruz"
                required
              />
            </label>
            <label>
              Course
              <input
                value={formData.course}
                onChange={(event) =>
                  setFormData((previous) => ({ ...previous, course: event.target.value }))
                }
                placeholder="BSIT"
              />
            </label>
            <button type="submit" disabled={isLoading}>Add Student</button>
          </form>

          <label className="select-wrap">
            Select pending student to enroll
            <select
              value={selectedStudent}
              onChange={(event) => setSelectedStudent(event.target.value)}
            >
              <option value="">Choose a student...</option>
              {pendingStudents.map((student) => (
                <option key={student.student_id} value={student.student_id}>
                  {student.student_id} - {student.student_name}
                </option>
              ))}
            </select>
          </label>
        </article>
      </section>

      <section className="grid">
        <article className="card table-card">
          <h2>Students</h2>
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Name</th>
                <th>Course</th>
                <th>Face Status</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {students.map((student) => (
                <tr key={student.student_id}>
                  <td>{student.student_id}</td>
                  <td>{student.student_name}</td>
                  <td>{student.course || '-'}</td>
                  <td>{student.has_face_data ? 'Enrolled' : 'Pending'}</td>
                  <td>
                    {student.has_face_data ? (
                      <button
                        type="button"
                        className="btn-table"
                        onClick={() => handleClearFaceData(student)}
                        disabled={isLoading}
                      >
                        Remove Face
                      </button>
                    ) : (
                      '-'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </article>

        <article className="card table-card">
          <h2>Attendance Logs</h2>
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Score</th>
                <th>Captured At</th>
              </tr>
            </thead>
            <tbody>
              {attendance.map((row) => (
                <tr key={row.id}>
                  <td>{row.student_name}</td>
                  <td>{row.match_score ?? '-'}</td>
                  <td>{row.captured_at || '-'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </article>
      </section>

      {pendingMatch && (
        <div className="modal-backdrop">
          <div className="modal">
            <p className="modal-label">Face matched</p>
            <p className="modal-name">{pendingMatch.student.student_name}</p>
            <p className="modal-sub">
              {pendingMatch.student.student_id}
              {pendingMatch.student.course ? ` · ${pendingMatch.student.course}` : ''}
            </p>
            <p className="modal-score">
              Confidence: {Math.round((pendingMatch.score ?? 0) * 100)}%
              {pendingMatch.votes != null && pendingMatch.valid_frames != null && (
                <> &middot; Matched {pendingMatch.votes}/{pendingMatch.valid_frames} frames</>
              )}
            </p>
            <p className="modal-question">Is this you?</p>
            <div className="modal-actions">
              <button onClick={handleConfirmAttendance} disabled={isLoading}>Yes, mark attendance</button>
              <button className="btn-deny" onClick={handleDenyAttendance} disabled={isLoading}>No, that's not me</button>
            </div>
          </div>
        </div>
      )}
    </main>
  )
}

export default App
