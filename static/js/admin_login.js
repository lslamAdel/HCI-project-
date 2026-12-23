(function () {
  const status = document.getElementById("admin-face-status");
  const submit = document.getElementById("admin-face-submit");

  setInterval(() => {
    const face = window.face?.raw();
    submit.disabled = true;
    if (!face || !face.available) {
      status.textContent = face?.error || "Face ID is unavailable.";
    } else if (!face.ready) {
      status.textContent = "Face ID is starting…";
    } else if (!face.enrolled.includes("Mostafa")) {
      status.textContent = "Mostafa has no saved face yet. Sign in as Mostafa, then save your face first.";
    } else if (face.identity === "Mostafa" && face.face) {
      status.textContent = "Mostafa recognized. Continue to the admin console.";
      submit.disabled = false;
    } else if (face.identity) {
      status.textContent = `${face.identity} recognized. Admin access is reserved for Mostafa.`;
    } else if (face.face) {
      status.textContent = "Face detected. Looking for the enrolled Mostafa profile…";
    } else {
      status.textContent = "Look toward the camera. Face ID will verify the enrolled profile.";
    }
  }, 300);
})();
