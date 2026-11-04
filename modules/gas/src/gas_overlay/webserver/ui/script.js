var eventList = [];
var autoSimulation = false;  // if true, the gas value will change automatically


async function getData(url) {
  var response = await fetch(url);
  var data = await response.json();
  return data;
}


async function postData(url, data) {
  if (data == undefined) {
    data = {};
  }

  var response = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify(data)
  });

  var result = await response.json();
  return result;
}


function addEvent(message) {
  var time = new Date().toLocaleTimeString();
  var fullMessage = "[" + time + "] " + message;

  eventList.unshift(fullMessage);

  if (eventList.length > 8) {
    eventList.pop();
  }

  var list = document.getElementById("eventList");
  list.innerHTML = "";

  for (var i = 0; i < eventList.length; i++) {
    var item = document.createElement("li");
    item.textContent = eventList[i];
    list.appendChild(item);
  }
}


function changeStatusColour(status) {
  var statusText = document.getElementById("statusText");

  statusText.className = "status";

  if (status == "online") {
    statusText.classList.add("online");
  } else if (status == "degraded") {
    statusText.classList.add("degraded");
  } else if (status == "offline") {
    statusText.classList.add("offline");
  } else if (status == "shutdown") {
    statusText.classList.add("shutdown");
  } else {
    statusText.classList.add("fault");
  }
}


function updateBars(gasValue, powerGenerated, status) {
  var gasBar = document.getElementById("gasBar");
  var powerBar = document.getElementById("powerBar");

  gasBar.style.width = gasValue + "%";

  var powerPercent = powerGenerated * 10;
  if (powerPercent > 100) {
    powerPercent = 100;
  }

  powerBar.style.width = powerPercent + "%";

  gasBar.className = "bar-fill";

  if (status == "online") {
    // default green colour
  } else if (status == "degraded") {
    gasBar.classList.add("warning");
  } else {
    gasBar.classList.add("danger");
  }
}


async function refreshDashboard() {
  try {
    var heartbeat = await getData("/api/heartbeat");
    var gasState = await getData("/api/gas_state");
    var gasStatus = await getData("/api/gas_status");
    var alerts = await getData("/api/outgoing_messages");

    var statePayload = gasState.payload;
    var statusPayload = gasStatus.payload;
    var heartbeatPayload = heartbeat.payload;

    document.getElementById("statusText").textContent = statePayload.status.toUpperCase();
    document.getElementById("gasValue").textContent = statePayload.gas_value;
    document.getElementById("powerGenerated").textContent = statusPayload.power_generated;
    document.getElementById("sequence").textContent = heartbeatPayload.sequence;
    document.getElementById("reasonText").textContent = statePayload.reason;

    changeStatusColour(statePayload.status);
    updateBars(statePayload.gas_value, statusPayload.power_generated, statePayload.status);

    document.getElementById("heartbeatMessage").textContent = JSON.stringify(heartbeat, null, 2);
    document.getElementById("stateMessage").textContent = JSON.stringify(gasState, null, 2);
    document.getElementById("generationMessage").textContent = JSON.stringify(gasStatus, null, 2);
    document.getElementById("alertMessages").textContent = JSON.stringify(alerts, null, 2);

  } catch (error) {
    console.log(error);
    addEvent("Dashboard refresh failed");
  }
}


async function simulateGas() {
  var result = await postData("/api/simulate");

  addEvent(
    "Gas simulation updated: " +
    result.gas_state.status +
    ", output " +
    result.gas_state.power_generated +
    " kW"
  );

  refreshDashboard();
}


async function setGasStatus(status) {
  var result = await postData("/api/gas_set", {
    status: status
  });

  addEvent("Manual gas status set to " + result.gas_state.status);

  refreshDashboard();
}


async function recoverGas() {
  var result = await postData("/api/recover");

  addEvent("Gas system recovered to " + result.gas_state.status);

  refreshDashboard();
}


async function powerDown() {
  var result = await postData("/api/power_down");

  addEvent("Power down event received. Gas status: " + result.gas_state.status);

  refreshDashboard();
}


async function automaticSimulationLoop() {
  if (autoSimulation == true) {
    var result = await postData("/api/simulate");

    addEvent(
      "Auto simulation: " +
      result.gas_state.status +
      ", output " +
      result.gas_state.power_generated +
      " kW"
    );

    refreshDashboard();
  }
}


// first loading
refreshDashboard();
addEvent("Gas dashboard started");

// refresh page data
setInterval(refreshDashboard, 3000);

// optional auto simulation
setInterval(automaticSimulationLoop, 8000);