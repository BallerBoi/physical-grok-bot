(() => {
  const STATES = ["idle", "listening", "thinking", "speaking", "error"];
  const ASSETS = {
    idle: "assets/idle.png",
    listening: "assets/listening.png",
    thinking: "assets/thinking.png",
    speaking: "assets/speaking.png",
    error: "assets/error.png",
  };

  const orb = document.getElementById("orb");
  const faceImg = document.getElementById("face-img");
  const stateLabel = document.getElementById("state-label");
  const canvas = document.getElementById("waveform");
  const ctx = canvas.getContext("2d");

  let currentState = "idle";
  let ws = null;
  let reconnectTimer = null;
  let pressTimer = null;
  let longPressFired = false;
  let waveAnim = null;
  let wavePhase = 0;
  let hudTimer = null;

  const LONG_PRESS_MS = 700;

  function showHudBriefly() {
    orb.classList.add("show-hud");
    clearTimeout(hudTimer);
    hudTimer = setTimeout(() => orb.classList.remove("show-hud"), 2200);
  }

  function setFace(state) {
    const next = STATES.includes(state) ? state : "idle";
    if (next === currentState && faceImg.dataset.state === next) return;

    currentState = next;
    faceImg.dataset.state = next;
    stateLabel.textContent = next.toUpperCase();
    orb.className = `orb state-${next}`;
    if (document.activeElement === orb || orb.classList.contains("show-hud")) {
      /* keep hud if already visible */
    } else {
      showHudBriefly();
    }

    const preload = new Image();
    preload.src = ASSETS[next];
    preload.onload = () => {
      faceImg.src = ASSETS[next];
    };
    if (preload.complete) faceImg.src = ASSETS[next];

    if (next === "speaking") startWaveform();
    else stopWaveform();
  }

  function startWaveform() {
    stopWaveform();
    const draw = () => {
      const w = canvas.width;
      const h = canvas.height;
      ctx.clearRect(0, 0, w, h);

      const cx = w * 0.5;
      const cy = h * 0.62;
      const bars = 18;
      const gap = w * 0.012;
      const barW = w * 0.018;
      const total = bars * barW + (bars - 1) * gap;
      let x = cx - total / 2;

      for (let i = 0; i < bars; i++) {
        const n =
          0.35 +
          0.65 *
            Math.abs(
              Math.sin(wavePhase + i * 0.45) *
                Math.cos(wavePhase * 0.7 + i * 0.2)
            );
        const barH = h * 0.035 * (0.4 + n * 1.6);
        const y = cy - barH / 2;
        const grad = ctx.createLinearGradient(0, y, 0, y + barH);
        grad.addColorStop(0, "rgba(244, 196, 72, 0.15)");
        grad.addColorStop(0.5, "rgba(244, 196, 72, 0.85)");
        grad.addColorStop(1, "rgba(244, 196, 72, 0.15)");
        ctx.fillStyle = grad;
        roundRect(ctx, x, y, barW, barH, barW / 2);
        ctx.fill();
        x += barW + gap;
      }

      wavePhase += 0.14;
      waveAnim = requestAnimationFrame(draw);
    };
    waveAnim = requestAnimationFrame(draw);
  }

  function stopWaveform() {
    if (waveAnim) cancelAnimationFrame(waveAnim);
    waveAnim = null;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
  }

  function roundRect(c, x, y, w, h, r) {
    c.beginPath();
    c.moveTo(x + r, y);
    c.arcTo(x + w, y, x + w, y + h, r);
    c.arcTo(x + w, y + h, x, y + h, r);
    c.arcTo(x, y + h, x, y, r);
    c.arcTo(x, y, x + w, y, r);
    c.closePath();
  }

  function send(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(msg));
    }
  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const url = `${proto}://${location.host}/ws`;
    ws = new WebSocket(url);

    ws.onopen = () => {
      send({ type: "hello" });
      showHudBriefly();
    };

    ws.onmessage = (ev) => {
      let data;
      try {
        data = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (data.type === "state" && data.state) {
        setFace(String(data.state).toLowerCase());
      }
    };

    ws.onclose = () => {
      clearTimeout(reconnectTimer);
      reconnectTimer = setTimeout(connect, 800);
    };

    ws.onerror = () => {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    };
  }

  function onPressStart(ev) {
    if (ev.type === "mousedown" && ev.button !== 0) return;
    longPressFired = false;
    orb.classList.add("pressed");
    clearTimeout(pressTimer);
    pressTimer = setTimeout(() => {
      longPressFired = true;
      orb.classList.remove("pressed");
      send({ type: "longpress" });
    }, LONG_PRESS_MS);
  }

  function onPressEnd(ev) {
    if (ev.type === "mouseup" && ev.button !== 0) return;
    orb.classList.remove("pressed");
    clearTimeout(pressTimer);
    if (!longPressFired) send({ type: "tap" });
    longPressFired = false;
  }

  function onPressCancel() {
    orb.classList.remove("pressed");
    clearTimeout(pressTimer);
    longPressFired = false;
  }

  orb.addEventListener("pointerdown", onPressStart);
  orb.addEventListener("pointerup", onPressEnd);
  orb.addEventListener("pointercancel", onPressCancel);
  orb.addEventListener("pointerleave", (ev) => {
    if (ev.buttons) onPressCancel();
  });

  // Touch devices: prevent scroll/zoom steal
  orb.addEventListener(
    "touchstart",
    (e) => {
      e.preventDefault();
      onPressStart(e);
    },
    { passive: false }
  );
  orb.addEventListener(
    "touchend",
    (e) => {
      e.preventDefault();
      onPressEnd(e);
    },
    { passive: false }
  );

  window.addEventListener("keydown", (ev) => {
    if (ev.repeat) return;
    const k = ev.key;

    if (k === " " || k === "Spacebar") {
      ev.preventDefault();
      send({ type: "tap" });
      return;
    }
    if (k === "i" || k === "I") {
      send({ type: "longpress" });
      return;
    }
    if (k === "e" || k === "E") {
      send({ type: "error" });
      return;
    }
    if (k === "r" || k === "R") {
      send({ type: "reset" });
      return;
    }
    if (k >= "1" && k <= "5") {
      const forced = STATES[Number(k) - 1];
      send({ type: "force_state", state: forced.toUpperCase() });
    }
  });

  // Prefetch all faces
  Object.values(ASSETS).forEach((src) => {
    const img = new Image();
    img.src = src;
  });

  setFace("idle");
  connect();
  showHudBriefly();
})();
