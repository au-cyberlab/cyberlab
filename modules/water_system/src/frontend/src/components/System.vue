<template>
  <div class="min-h-screen bg-gray-100 py-12 px-4 sm:px-6 lg:px-8">
    <div class="max-w-6xl mx-auto">
      <div class="text-center mb-10">
        <h1 class="text-3xl font-bold text-gray-900">Hydro Power Simulation</h1>
        <p class="text-gray-600 mt-2">Configure parameters, start a simulation, and view results</p>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-3 gap-8">
        <!-- Left Column: Parameter Card + Action Buttons -->
        <div class="lg:col-span-2">
          <!-- Parameter Card -->
          <div class="bg-white rounded-xl shadow-md overflow-hidden mb-8">
            <div class="p-6">
              <h2 class="text-xl font-semibold text-gray-800 mb-4">Simulation Parameters</h2>
              <div class="grid grid-cols-1 md:grid-cols-2 gap-6">
                <div>
                  <label class="block text-sm font-medium text-gray-700">Water Flow Rate (m³/s)</label>
                  <input type="number" v-model.number="params.flowRate" step="1" min="0" max="100"
                         class="mt-1 w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500" />
                  <p class="text-xs text-gray-500 mt-1">Range: 0 – 100, parameter: turbine.Vdot_n</p>
                </div>
                <div>
                  <label class="block text-sm font-medium text-gray-700">Gate Opening (%)</label>
                  <input type="number" v-model.number="params.gateOpening" step="5" min="0" max="100"
                         class="mt-1 w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500" />
                  <p class="text-xs text-gray-500 mt-1">0% = closed, 100% = fully open, parameter: turbine.u_n</p>
                </div>
                <div>
                  <label class="block text-sm font-medium text-gray-700">Water Head (m)</label>
                  <input type="number" v-model.number="params.head" step="5" min="50" max="200"
                         class="mt-1 w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500" />
                  <p class="text-xs text-gray-500 mt-1">Range: 50 – 200, parameter: turbine.H_n</p>
                </div>
                <div>
                  <label class="block text-sm font-medium text-gray-700">Simulation Time (s)</label>
                  <input type="number" v-model.number="params.simulationTime" step="5" min="10" max="60"
                         class="mt-1 w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500" />
                  <p class="text-xs text-gray-500 mt-1">Duration in seconds</p>
                </div>
              </div>
            </div>
          </div>

          <!-- Action Buttons -->
          <div class="flex flex-wrap gap-4 justify-start mb-8">
            
            <button @click="startAutoSimulation"
            class="px-6 py-2 bg-green-600 text-white font-medium rounded-lg shadow hover:bg-green-700 focus:outline-none focus:ring-2 focus:ring-green-500 transition">
            🚀 Start Simulation
            </button>
            <button @click="stopAutoSimulation"
            class="px-6 py-2 bg-green-600 text-white font-medium rounded-lg shadow hover:bg-green-700 focus:outline-none focus:ring-2 focus:ring-green-500 transition">
            ⏸️ Stop System
            </button>
            
          </div>

          <!-- Status Message -->
          <div v-if="statusMessage" class="text-center mb-4 text-sm text-gray-700">
            {{ statusMessage }}
          </div>

          <!-- Chart Section -->
          <div v-if="chartDataReady" class="bg-white rounded-xl shadow-md p-4">
            <h3 class="text-lg font-medium text-gray-800 mb-2">Power Output Over Time</h3>
            <canvas ref="chartCanvas" class="w-full h-96"></canvas>
          </div>
          <div v-else class="bg-white rounded-xl shadow-md p-8 text-center text-gray-500">
            No results yet. Click "Start Simulation" to run a simulation, or select a completed job from the history list.
          </div>
        </div>

        <!-- Right Column: History List -->
        <div class="lg:col-span-1">
          <div class="bg-white rounded-xl shadow-md overflow-hidden sticky top-4">
            <div class="p-4 border-b border-gray-200">
              <h2 class="text-lg font-semibold text-gray-800">Simulation History</h2>
              <p class="text-xs text-gray-500 mt-1">Click any job to view its power curve</p>
            </div>
            <div class="max-h-96 overflow-y-auto">
              <div v-if="jobsList.length === 0" class="p-4 text-center text-gray-500 text-sm">
                No jobs yet. Start a simulation.
              </div>
              <div v-for="job in jobsList" :key="job.job_id"
                   @click="fetchResultsForJob(job.job_id)"
                   class="p-3 border-b border-gray-100 hover:bg-gray-50 cursor-pointer transition"
                   :class="{ 'bg-blue-50': selectedJobId === job.job_id }">
                <div class="flex justify-between items-start">
                  <div class="flex-1 min-w-0">
                    <p class="text-sm font-medium text-gray-900 truncate">#{{ job.job_id }}</p>
                    <p class="text-xs text-gray-500 mt-1">
                      Status: 
                      <span :class="{
                        'text-yellow-600': job.status === 'pending' || job.status === 'running',
                        'text-green-600': job.status === 'completed',
                        'text-red-600': job.status === 'failed'
                      }">{{ job.status }}</span>
                    </p>
          
                    <p class="text-xs text-gray-400 mt-0.5">{{ job.created_at }}</p>
                    <p class="text-xs text-gray-500 mt-0.5">{{ job.params }}</p>

                  </div>
                  <div class="ml-2">
                    <svg v-if="job.status === 'completed'" class="w-4 h-4 text-green-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"></path>
                    </svg>
                    <svg v-else-if="job.status === 'pending' || job.status === 'running'" class="w-4 h-4 text-yellow-500 animate-spin" fill="none" viewBox="0 0 24 24">
                      <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                      <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                    </svg>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>


      <div class="bg-white rounded-xl shadow-md overflow-hidden mt-6">
        <div class="p-4 border-b border-gray-200 bg-gray-50">
          <h2 class="text-lg font-semibold text-gray-800">Backend API</h2>
        </div>
        <div class="p-4 space-y-3">
          <div>
            <code class="text-sm bg-gray-100 px-2 py-1 rounded font-mono text-blue-700">GET http://localhost:5000/api/results/{job_id}</code>
            <p class="text-xs text-gray-600 mt-1">Get simulation results for a specific job ID.</p>
          </div>
          <div>
            <p class="text-xs font-medium text-gray-700">Response Example (success):</p>
            <pre class="text-xs bg-gray-900 text-gray-100 p-3 rounded-md overflow-x-auto mt-1"><code>{
  "job_id": "12",
  "status": "completed",
  "time": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 10],
  "power": [0, -900830.25, -899594.84, ...]
}</code></pre>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onUnmounted, nextTick } from 'vue'
import Chart from 'chart.js/auto'

const params = ref({
  flowRate: 50,
  gateOpening: 70,
  head: 120,
  simulationTime: 10
})

const statusMessage = ref('')
const chartDataReady = ref(false)
const chartCanvas = ref(null)
const jobId = ref(null)
const selectedJobId = ref(null)
let chartInstance = null
let telemetryTimeout = null
let telemetryStartTime = null
let activeTelemetryJobId = null
let latestSimulationResult = null

// History list
const jobsList = ref([])

const fetchJobsList = async () => {
  try {
    const response = await fetch('/api/results')
    if (!response.ok) throw new Error('Failed to fetch jobs')
    const data = await response.json()
    console.log("Fetch jobs:", data)
    console.log("Fetch results:", data.results)
    jobsList.value = data.results
  } catch (err) {
    console.error('Fetch jobs error:', err)
    statusMessage.value = 'Failed to load simulation history.'
  }
}

const refreshJobsList = () => {
  fetchJobsList()
  statusMessage.value = 'History refreshed.'
}

const startSimulation = async () => {
  statusMessage.value = 'Starting simulation (asynchronous)...'
  try {
    const response = await fetch('/api/simulate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        flow_rate: params.value.flowRate,
        gate_opening: params.value.gateOpening,
        head: params.value.head,
        simulation_time: params.value.simulationTime
      })
    })
    if (!response.ok) throw new Error('Start simulation failed')
    const data = await response.json()
    jobId.value = data.job_id
    statusMessage.value = '✅ Simulation started successfully!'
    chartDataReady.value = false
    if (chartInstance) {
      chartInstance.destroy()
      chartInstance = null
    }

    setTimeout(() => fetchJobsList(), 1000)
    return data.job_id

  } catch (err) {
    statusMessage.value = '❌ Failed to start simulation.'
    console.error(err)
    return null
  }
}

const autoSim = ref(false)

const stopTelemetrySchedule = () => {
  if (telemetryTimeout) {
    clearTimeout(telemetryTimeout)
    telemetryTimeout = null
  }
}

const stopAutoSimulation = async () => {
  autoSim.value = false
  stopTelemetrySchedule()
  activeTelemetryJobId = null
  statusMessage.value = 'Power system updates stopped.'
  console.log("Power system telemetry stopped.")
}

const startAutoSimulation = async () => {
  stopTelemetrySchedule()
  autoSim.value = true
  activeTelemetryJobId = null
  latestSimulationResult = null
  telemetryStartTime = Date.now()
  console.log("Power system telemetry started.")

  const startedJobId = await startSimulation()
  if (!startedJobId || !autoSim.value) {
    return
  }

  activeTelemetryJobId = startedJobId
  scheduleTelemetryUpdate(startedJobId, 10)
}

const fetchResultsForJob = async (targetJobId, options = {}) => {
  if (!targetJobId) {
    statusMessage.value = 'Invalid job ID.'
    return null
  }
  statusMessage.value = 'Fetching simulation results...'
  selectedJobId.value = targetJobId
  try {
    const response = await fetch(`/api/results/${targetJobId}`)
    if (!response.ok) {
      const errData = await response.json()
      const errorMessage = errData.error || 'Fetch results failed'
      if (options.suppressPendingError && errorMessage === 'Job not completed') {
        return null
      }
      throw new Error(errorMessage)
    }
    const data = await response.json()
    if (data.status === 'pending' || data.status === 'running') {
      statusMessage.value = `Job ${targetJobId} is still ${data.status}. Please wait.`
      return
    }
    if (data.status === 'failed') {
      statusMessage.value = `Job failed: ${data.error}`
      return
    }
    if (data.time && data.power) {
      const powerOutput = data.power.map((value) => Math.abs(value))
      chartDataReady.value = true
      await nextTick()
      if (chartCanvas.value) {
        renderChart(data.time, powerOutput)
        statusMessage.value = `📈 Results for job ${targetJobId} loaded.`

        return {
          time: data.time,
          power: powerOutput
        }
      } else {
        statusMessage.value = 'Canvas element not found.'
      }
    } else {
      statusMessage.value = 'No valid time/power data in response.'
    }
  } catch (err) {
    statusMessage.value = `Failed to fetch results: ${err.message}`
    console.error(err)
  }
  return null
}

const getMaxSimulationSecond = (time) => {
  if (!time.length) return 0
  return time.reduce((maxSecond, value) => Math.max(maxSecond, Number(value)), 0)
}

const getPowerAtSecond = (time, power, targetSecond) => {
  if (!time.length || !power.length) return 0
  const index = time.reduce((bestIndex, value, currentIndex) => {
    return Math.abs(Number(value) - targetSecond) < Math.abs(Number(time[bestIndex]) - targetSecond)
      ? currentIndex
      : bestIndex
  }, 0)
  return parseFloat((power[index] ?? 0).toFixed(2))
}

const scheduleTelemetryUpdate = (targetJobId, targetSecond) => {
  stopTelemetrySchedule()
  if (!autoSim.value || activeTelemetryJobId !== targetJobId) {
    return
  }

  const elapsedMs = Date.now() - telemetryStartTime
  const delayMs = Math.max(targetSecond * 1000 - elapsedMs, 0)
  telemetryTimeout = setTimeout(() => {
    sendTelemetryForSecond(targetJobId, targetSecond)
  }, delayMs)
}

const sendTelemetryForSecond = async (targetJobId, targetSecond) => {
  if (!autoSim.value || activeTelemetryJobId !== targetJobId) {
    return
  }

  if (!latestSimulationResult) {
    latestSimulationResult = await fetchResultsForJob(targetJobId, { suppressPendingError: true })
    if (!autoSim.value || activeTelemetryJobId !== targetJobId) {
      return
    }
    if (!latestSimulationResult) {
      statusMessage.value = `Waiting for simulation results before sending ${targetSecond}s power.`
      telemetryTimeout = setTimeout(() => {
        sendTelemetryForSecond(targetJobId, targetSecond)
      }, 2000)
      return
    }
  }

  const maxSimulationSecond = getMaxSimulationSecond(latestSimulationResult.time)
  if (targetSecond > maxSimulationSecond) {
    autoSim.value = false
    stopTelemetrySchedule()
    statusMessage.value = `Power system updates complete at ${maxSimulationSecond}s.`
    return
  }

  const currentPower = getPowerAtSecond(latestSimulationResult.time, latestSimulationResult.power, targetSecond)
  await postOut(targetJobId, currentPower, targetSecond)
  scheduleTelemetryUpdate(targetJobId, targetSecond + 10)
}

const postOut = async (targetJobId, powerValue, targetSecond) => {
  statusMessage.value = `Posting ${targetSecond}s simulation power...`
  selectedJobId.value = targetJobId
  const now = new Date();
  const iso = now.toISOString(); // "2026-06-05T12:34:56.789Z"
  const timestamp = iso.slice(0, 19).replace(/[-:]/g, '') + 'Z'; // "20260605T123456Z"
  const dataId = `water-telemetry-${timestamp}`;
  const lastUpdate = iso.slice(0, 19) + 'Z'; // "2026-06-05T12:34:56Z"


  try {
    const response = await fetch("/power-system-host/jsonrpc", {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        jsonrpc: "2.0",
        method: "currentData",
        "params": {
          "water0/Status": "ONLINE",
          "water0/AvailablePowerKw": powerValue,
          "water0/Faulted": false,
          "water0/LastUpdateTs": lastUpdate
        },
        id: dataId
      })
    })
    if (!response.ok) {
      const errData = await response.json()
      throw new Error(errData.error || 'Post data failed')
    }
    const data = await response.json()
    console.log("Post data:", data)   
    
  } catch (err) {
    statusMessage.value = `Failed to post results: ${err.message}`
    console.error(err)
  }
}





const fetchResults = async () => {
  if (jobId.value) {
    await fetchResultsForJob(jobId.value)
  } else {
    statusMessage.value = 'No simulation job found. Please start a simulation first or select from history.'
  }
}

const renderChart = (time, power) => {
  if (chartInstance) chartInstance.destroy()
  const ctx = chartCanvas.value.getContext('2d')
  chartInstance = new Chart(ctx, {
    type: 'line',
    data: {
      labels: time,
      datasets: [{
        label: 'Generator Power (W)',
        data: power,
        borderColor: 'rgb(59, 130, 246)',
        backgroundColor: 'rgba(59, 130, 246, 0.1)',
        borderWidth: 2,
        fill: true,
        tension: 0.2
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: true,
      scales: {
        x: { title: { display: true, text: 'Time (s)' } },
        y: { title: { display: true, text: 'Power (W)' }, beginAtZero: true }
      },
      plugins: {
        tooltip: { mode: 'index', intersect: false },
        legend: { position: 'top' }
      }
    }
  })
}

onMounted(() => {
  fetchJobsList()
})

onUnmounted(() => {
  stopTelemetrySchedule()
  if (chartInstance) chartInstance.destroy()
})
</script>
