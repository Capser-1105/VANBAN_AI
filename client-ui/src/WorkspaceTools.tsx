import { useEffect, useRef, useState } from "react";
import SystemLogo from "./app/App";

export function ToolIcon({ name, size = 20 }: { name: string; size?: number }) {
  const shapes: Record<string, React.ReactNode> = {
    sun: (
      <>
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" />
      </>
    ),
    cloud: <path d="M7 19a5 5 0 1 1 1-9.9 6 6 0 0 1 11.5 2A4 4 0 0 1 19 19Z" />,
    rain: (
      <>
        <path d="M5 15a4 4 0 0 1 2-7.5 5 5 0 0 1 9.5 1A3.5 3.5 0 0 1 19 15M8 18l-1 3m6-3-1 3m6-3-1 3" />
      </>
    ),
    wind: (
      <>
        <path d="M3 8h11a3 3 0 1 0-3-3M3 12h15a3 3 0 1 1-3 3M3 16h5a3 3 0 1 1-3 3" />
      </>
    ),
    drop: <path d="M12 3S5 11 5 15a7 7 0 0 0 14 0c0-4-7-12-7-12Z" />,
    refresh: (
      <>
        <path d="M20 3v5h-5M4 21v-5h5" />
        <path d="M20 8A8 8 0 0 0 5 6M4 16a8 8 0 0 0 15 2" />
      </>
    ),
    pin: (
      <>
        <path d="M20 10c0 6-8 11-8 11S4 16 4 10a8 8 0 0 1 16 0Z" />
        <circle cx="12" cy="10" r="2.5" />
      </>
    ),
    play: <path d="m9 5 11 7-11 7V5Z" />,
    pause: (
      <>
        <path d="M8 5v14M16 5v14" />
      </>
    ),
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    check: <path d="m5 12 4 4L19 6" />,
    plus: <path d="M12 5v14M5 12h14" />,
    close: <path d="m6 6 12 12M6 18 18 6" />,
    calendar: (
      <>
        <rect x="3" y="5" width="18" height="16" rx="3" />
        <path d="M7 3v4M17 3v4M3 11h18" />
      </>
    ),
    left: <path d="m14 6-6 6 6 6" />,
    right: <path d="m10 6 6 6-6 6" />,
    download: (
      <>
        <path d="M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4" />
      </>
    ),
  };
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {shapes[name] || shapes.clock}
    </svg>
  );
}

const cities = [
  { name: "Hà Nội", lat: 21.0285, lon: 105.8542 },
  { name: "TP. Hồ Chí Minh", lat: 10.8231, lon: 106.6297 },
  { name: "Đà Nẵng", lat: 16.0544, lon: 108.2022 },
  { name: "Huế", lat: 16.4637, lon: 107.5909 },
  { name: "Cần Thơ", lat: 10.0452, lon: 105.7469 },
];
type Weather = {
  temp: number;
  feels: number;
  humidity: number;
  wind: number;
  code: number;
  max: number;
  min: number;
  rain: number;
  time: string;
};
function conditions(code: number) {
  if (code === 0) return { label: "Trời quang", icon: "sun" };
  if (code <= 3) return { label: code === 1 ? "Ít mây" : "Nhiều mây", icon: "cloud" };
  if (code <= 48) return { label: "Có sương mù", icon: "cloud" };
  if (code >= 95) return { label: "Mưa dông", icon: "rain" };
  if ((code >= 71 && code <= 77) || code === 85 || code === 86)
    return { label: "Có tuyết", icon: "cloud" };
  return { label: "Có mưa", icon: "rain" };
}

export function WeatherCard() {
  const [cityIndex, setCityIndex] = useState(0);
  const [coordinates, setCoordinates] = useState<{ lat: number; lon: number } | null>(null);
  const [locationName, setLocationName] = useState("Đang xác định vị trí…");
  const [locationError, setLocationError] = useState("");
  const [weather, setWeather] = useState<Weather | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [refresh, setRefresh] = useState(0);
  const locate = () => {
    if (!navigator.geolocation) { setLocationError("Trình duyệt không hỗ trợ định vị."); setState("error"); return; }
    setState("loading"); setLocationError(""); setLocationName("Đang xác định vị trí…");
    navigator.geolocation.getCurrentPosition(
      (position) => { setCoordinates({ lat: position.coords.latitude, lon: position.coords.longitude }); setLocationName("Vị trí hiện tại"); setCityIndex(-1); setRefresh(n => n + 1); },
      (error) => { setCoordinates(null); setLocationError(error.code === error.PERMISSION_DENIED ? "Cần cho phép truy cập vị trí hoặc chọn thành phố thủ công." : "Không lấy được vị trí. Hãy thử lại hoặc chọn thành phố thủ công."); setState("error"); },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 300000 },
    );
  };
  useEffect(() => { locate(); }, []);
  useEffect(() => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    let disposed = false;
    setState("loading");
    setWeather(null);
    if (cityIndex < 0 && !coordinates) { window.clearTimeout(timeout); return () => controller.abort(); }
    const city = cityIndex >= 0 ? cities[cityIndex] : null;
    const params = new URLSearchParams({
      latitude: String(coordinates?.lat ?? city?.lat),
      longitude: String(coordinates?.lon ?? city?.lon),
      current:
        "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
      daily: "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
      timezone: "Asia/Ho_Chi_Minh",
      forecast_days: "1",
    });
    fetch(`https://api.open-meteo.com/v1/forecast?${params}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error("weather");
        return response.json();
      })
      .then((data) => {
        const c = data.current,
          d = data.daily;
        const values = [
          c?.temperature_2m,
          c?.apparent_temperature,
          c?.relative_humidity_2m,
          c?.wind_speed_10m,
          c?.weather_code,
          d?.temperature_2m_max?.[0],
          d?.temperature_2m_min?.[0],
          d?.precipitation_probability_max?.[0],
        ];
        if (
          !values.every((value) => typeof value === "number" && Number.isFinite(value)) ||
          typeof c?.time !== "string"
        )
          throw new Error("invalid");
        if (disposed) return;
        setWeather({
          temp: c.temperature_2m,
          feels: c.apparent_temperature,
          humidity: c.relative_humidity_2m,
          wind: c.wind_speed_10m,
          code: c.weather_code,
          max: d.temperature_2m_max[0],
          min: d.temperature_2m_min[0],
          rain: d.precipitation_probability_max[0],
          time: c.time,
        });
        setState("ready");
      })
      .catch(() => {
        if (!disposed) setState("error");
      })
      .finally(() => window.clearTimeout(timeout));
    return () => {
      disposed = true;
      controller.abort();
      window.clearTimeout(timeout);
    };
  }, [cityIndex, coordinates, refresh]);
  const condition = conditions(weather?.code ?? 0);
  return (
    <section
      className="weather-card"
      aria-label="Thời tiết hôm nay"
      aria-busy={state === "loading"}
    >
      <header>
        <span>
          <ToolIcon name="pin" size={14} />
          <select
            aria-label="Thành phố xem thời tiết"
            value={cityIndex}
            onChange={(e) => { const next = Number(e.target.value); setCityIndex(next); setCoordinates(null); setLocationError(""); setLocationName(next < 0 ? "Vị trí hiện tại" : cities[next].name); }}
          >
            <option value={-1}>Vị trí hiện tại</option>
            {cities.map((city, i) => (
              <option key={city.name} value={i}>
                {city.name}
              </option>
            ))}
          </select>
        </span>
        <button
          className="tool-icon-btn"
          aria-label="Cập nhật thời tiết"
          onClick={() => cityIndex < 0 ? locate() : setRefresh((n) => n + 1)}
          disabled={state === "loading"}
        >
          <ToolIcon name="refresh" size={15} />
        </button>
      </header>
      {weather && state === "ready" ? (
        <>
          <div className="weather-main">
            <div>
              <span className="weather-eyebrow">THỜI TIẾT HÔM NAY</span>
              <div className="temperature">
                {Math.round(weather.temp)}
                <sup>°C</sup>
              </div>
              <p>
                {condition.label} <span>· Cảm giác {Math.round(weather.feels)}°</span>
              </p>
            </div>
            <div className={`weather-symbol ${condition.icon}`}>
              <ToolIcon name={condition.icon} size={64} />
            </div>
          </div>
          <div className="weather-metrics">
            <span>
              <ToolIcon name="drop" size={13} />
              {weather.humidity}% <small>Độ ẩm</small>
            </span>
            <span>
              <ToolIcon name="wind" size={13} />
              {Math.round(weather.wind)} <small>km/h</small>
            </span>
            <span>
              <ToolIcon name="rain" size={13} />
              {weather.rain}% <small>Mưa</small>
            </span>
          </div>
          <footer>
            <span>
              {Math.round(weather.min)}° / {Math.round(weather.max)}° · {weather.time.slice(11, 16)}
            </span>
            <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">
              Open-Meteo ↗
            </a>
          </footer>
        </>
      ) : (
        <div className="weather-state" role="status">
          <ToolIcon name={state === "loading" ? "cloud" : "wind"} size={40} />
          <strong>
            {state === "loading" ? "Đang cập nhật thời tiết…" : "Chưa tải được thời tiết"}
          </strong>
          <p>
            {state === "loading"
              ? `Dự báo hôm nay tại ${locationName}`
              : locationError || "Kiểm tra kết nối mạng rồi thử lại."}
          </p>
          {state === "error" && (
            <button className="secondary-btn" onClick={() => setRefresh((n) => n + 1)}>
              Thử lại
            </button>
          )}
        </div>
      )}
    </section>
  );
}

export function LiveClock() {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className="live-clock">
      <span className="clock-dot" />
      <strong>
        {now.toLocaleTimeString("vi-VN", {
          hour: "2-digit",
          minute: "2-digit",
          timeZone: "Asia/Ho_Chi_Minh",
        })}
      </strong>
      <span>Giờ Việt Nam</span>
    </div>
  );
}

export function FocusTimer() {
  const [minutes, setMinutes] = useState(25);
  const [remaining, setRemaining] = useState(25 * 60);
  const [running, setRunning] = useState(false);
  const [finished, setFinished] = useState(false);
  const deadline = useRef(0);
  useEffect(() => {
    if (!running) return;
    const tick = () => {
      const seconds = Math.max(0, Math.ceil((deadline.current - Date.now()) / 1000));
      setRemaining(seconds);
      if (seconds === 0) {
        setRunning(false);
        setFinished(true);
      }
    };
    const timer = window.setInterval(tick, 250);
    tick();
    return () => window.clearInterval(timer);
  }, [running]);
  const reset = (duration = minutes) => {
    setRunning(false);
    setRemaining(duration * 60);
    setFinished(false);
  };
  return (
    <section className="work-card focus-card" id="focus-tool">
      <div className="work-card-heading">
        <span className="tool-label">
          <ToolIcon name="clock" size={17} />
          Nhịp tập trung
        </span>
        <span className="utility-tag">POMODORO</span>
      </div>
      <div className="timer-modes">
        {[25, 5].map((value) => (
          <button
            key={value}
            className={minutes === value ? "active" : ""}
            aria-pressed={minutes === value}
            onClick={() => {
              setMinutes(value);
              reset(value);
            }}
          >
            {value === 25 ? "Tập trung · 25 phút" : "Nghỉ ngắn · 5 phút"}
          </button>
        ))}
      </div>
      <div className="timer-face">
        <svg viewBox="0 0 180 180" aria-hidden="true">
          <circle cx="90" cy="90" r="81" className="timer-track" />
          <circle
            cx="90"
            cy="90"
            r="81"
            className="timer-progress"
            strokeDasharray={509}
            strokeDashoffset={509 * (1 - remaining / (minutes * 60))}
          />
        </svg>
        <div>
          <strong>
            {String(Math.floor(remaining / 60)).padStart(2, "0")}
            <span>:</span>
            {String(remaining % 60).padStart(2, "0")}
          </strong>
          <span>
            {running
              ? "Từng phút đều có ý nghĩa"
              : finished
                ? "Hoàn thành, nghỉ một chút nhé!"
                : "Sẵn sàng khi bạn sẵn sàng"}
          </span>
        </div>
      </div>
      <div className="timer-actions">
        <button
          className="primary-btn"
          onClick={() => {
            if (running) {
              setRemaining(Math.max(0, Math.ceil((deadline.current - Date.now()) / 1000)));
              setRunning(false);
            } else {
              const value = remaining || minutes * 60;
              setRemaining(value);
              deadline.current = Date.now() + value * 1000;
              setFinished(false);
              setRunning(true);
            }
          }}
        >
          <ToolIcon name={running ? "pause" : "play"} size={15} />
          {running
            ? "Tạm dừng"
            : remaining < minutes * 60 && remaining > 0
              ? "Tiếp tục"
              : "Bắt đầu"}
        </button>
        <button className="secondary-btn" aria-label="Đặt lại bộ đếm" onClick={() => reset()}>
          <ToolIcon name="refresh" size={16} />
        </button>
      </div>
      <p className="tool-footnote" role="status">
        {finished
          ? "Phiên đã kết thúc. Bạn đã làm rất tốt!"
          : "Bộ đếm tiếp tục khi chuyển mục; tải lại trang sẽ đặt lại."}
      </p>
    </section>
  );
}

export function SessionTasks() {
  const [tasks, setTasks] = useState<{ id: number; text: string; done: boolean }[]>([]);
  const [text, setText] = useState("");
  const done = tasks.filter((task) => task.done).length;
  return (
    <section className="work-card task-card">
      <div className="work-card-heading">
        <span className="tool-label">
          <ToolIcon name="check" size={17} />
          Việc cần làm
        </span>
        <span className="utility-tag">
          {done}/{tasks.length} hoàn tất
        </span>
      </div>
      <p className="tool-description">Dành chỗ cho những điều quan trọng hôm nay.</p>
      <form
        className="task-input"
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) return;
          setTasks((items) => [...items, { id: Date.now(), text: text.trim(), done: false }]);
          setText("");
        }}
      >
        <input
          aria-label="Công việc mới"
          placeholder="Thêm một việc cần làm..."
          maxLength={160}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button aria-label="Thêm công việc" disabled={!text.trim()}>
          <ToolIcon name="plus" size={18} />
        </button>
      </form>
      <div className="task-list">
        {tasks.length ? (
          tasks.map((task) => (
            <div key={task.id} className={`task-item ${task.done ? "done" : ""}`}>
              <label>
                <input
                  type="checkbox"
                  checked={task.done}
                  onChange={() =>
                    setTasks((items) =>
                      items.map((item) =>
                        item.id === task.id ? { ...item, done: !item.done } : item,
                      ),
                    )
                  }
                />
                <span>{task.text}</span>
              </label>
              <button
                className="tool-icon-btn"
                aria-label={`Xóa ${task.text}`}
                onClick={() => setTasks((items) => items.filter((item) => item.id !== task.id))}
              >
                <ToolIcon name="close" size={14} />
              </button>
            </div>
          ))
        ) : (
          <div className="tasks-empty">
            <span>
              <ToolIcon name="check" size={23} />
            </span>
            <strong>Một khởi đầu thật gọn gàng</strong>
            <p>Thêm công việc đầu tiên của bạn ở trên.</p>
          </div>
        )}
      </div>
      <footer>
        <span>Chỉ lưu trong phiên hiện tại</span>
        <button
          disabled={!done}
          onClick={() => setTasks((items) => items.filter((item) => !item.done))}
        >
          Xóa việc đã xong
        </button>
      </footer>
    </section>
  );
}

export function MiniCalendar() {
  const today = new Date();
  const [month, setMonth] = useState(() => new Date(today.getFullYear(), today.getMonth(), 1));
  const start = (month.getDay() + 6) % 7;
  const days = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const move = (step: number) =>
    setMonth((date) => new Date(date.getFullYear(), date.getMonth() + step, 1));
  return (
    <section className="work-card calendar-card" id="calendar-tool">
      <div className="work-card-heading">
        <span className="tool-label">
          <ToolIcon name="calendar" size={17} />
          Lịch của bạn
        </span>
        <button
          className="today-link"
          onClick={() => setMonth(new Date(today.getFullYear(), today.getMonth(), 1))}
        >
          Hôm nay
        </button>
      </div>
      <div className="calendar-nav">
        <strong>{month.toLocaleDateString("vi-VN", { month: "long", year: "numeric" })}</strong>
        <div>
          <button className="tool-icon-btn" aria-label="Tháng trước" onClick={() => move(-1)}>
            <ToolIcon name="left" size={15} />
          </button>
          <button className="tool-icon-btn" aria-label="Tháng sau" onClick={() => move(1)}>
            <ToolIcon name="right" size={15} />
          </button>
        </div>
      </div>
      <div className="calendar-grid">
        {["T2", "T3", "T4", "T5", "T6", "T7", "CN"].map((day) => (
          <span className="weekday" key={day}>
            {day}
          </span>
        ))}
        {Array.from({ length: start }, (_, i) => (
          <span key={`blank-${i}`} />
        ))}
        {Array.from({ length: days }, (_, i) => {
          const isToday =
            today.getFullYear() === month.getFullYear() &&
            today.getMonth() === month.getMonth() &&
            today.getDate() === i + 1;
          return (
            <span
              key={i}
              className={`${isToday ? "is-today" : ""} ${(start + i) % 7 > 4 ? "weekend" : ""}`}
              aria-current={isToday ? "date" : undefined}
            >
              {i + 1}
            </span>
          );
        })}
      </div>
      <p className="tool-footnote">Lịch dương · Theo múi giờ thiết bị</p>
    </section>
  );
}

export function BrandCard() {
  return (
    <section className="work-card brand-kit" id="brand-tool">
      <div className="work-card-heading">
        <span className="tool-label">Dấu ấn của hệ thống</span>
        <span className="utility-tag">BRAND IDENTITY</span>
      </div>
      <div className="brand-showcase">
        <SystemLogo size={80} />
        <div>
          <strong>
            VĂN BẢN <em>AI</em>
          </strong>
          <span>TÀI LIỆU GỌN GÀNG. TRI THỨC KẾT NỐI.</span>
        </div>
      </div>
      <p>
        Nếp gấp tài liệu kết hợp chữ <b>V</b> và điểm nối trí tuệ — gọn gàng, rõ ràng, sẵn sàng kết
        nối.
      </p>
      <footer>
        <div className="brand-swatches">
          <i style={{ background: "#bd3045" }} />
          <i style={{ background: "#e6a0ae" }} />
          <span>#BD3045</span>
        </div>
        <a className="secondary-btn" href="/vanban-ai-logo.svg" download="VAN-BAN-AI-Logo.svg">
          <ToolIcon name="download" size={15} />
          Tải logo SVG
        </a>
      </footer>
    </section>
  );
}
