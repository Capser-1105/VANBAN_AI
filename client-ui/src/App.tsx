import { useEffect, useMemo, useRef, useState } from "react";
import SystemLogo from "./app/App";
import {
  WeatherCard,
  LiveClock,
  FocusTimer,
  SessionTasks,
  MiniCalendar,
  BrandCard,
  ToolIcon,
} from "./WorkspaceTools";

type View = "dashboard" | "documents" | "classification" | "utilities" | "settings";
type DocStatus = "classified" | "review" | "error";
type DocumentItem = {
  id: number;
  name: string;
  sourcePath?: string;
  type: string;
  category: string;
  issuer: string;
  number: string;
  date: string;
  status: DocStatus;
  confidence: number;
  pages: number;
  summary: string;
  content: string;
};

const icons: Record<string, React.ReactNode> = {
  grid: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="2" />
      <rect x="14" y="3" width="7" height="7" rx="2" />
      <rect x="3" y="14" width="7" height="7" rx="2" />
      <rect x="14" y="14" width="7" height="7" rx="2" />
    </>
  ),
  file: (
    <>
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z" />
      <path d="M14 2v6h6M8 13h8M8 17h5" />
    </>
  ),
  layers: (
    <>
      <path d="m12 2 9 5-9 5-9-5 9-5Z" />
      <path d="m3 12 9 5 9-5M3 17l9 5 9-5" />
    </>
  ),
  settings: (
    <>
      <path d="M12 15.5A3.5 3.5 0 1 0 12 8a3.5 3.5 0 0 0 0 7.5Z" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.88l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.88-.34 1.7 1.7 0 0 0-1.03 1.56V21a2 2 0 1 1-4 0v-.09A1.7 1.7 0 0 0 9 19.36a1.7 1.7 0 0 0-1.88.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.7 1.7 0 0 0 4.63 15 1.7 1.7 0 0 0 3.08 14H3a2 2 0 1 1 0-4h.09A1.7 1.7 0 0 0 4.64 9a1.7 1.7 0 0 0-.34-1.88l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.7 1.7 0 0 0 9 4.63h.01A1.7 1.7 0 0 0 10 3.08V3a2 2 0 1 1 4 0v.09A1.7 1.7 0 0 0 15 4.64a1.7 1.7 0 0 0 1.88-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.7 1.7 0 0 0 19.37 9v.01A1.7 1.7 0 0 0 20.92 10H21a2 2 0 1 1 0 4h-.09A1.7 1.7 0 0 0 19.4 15Z" />
    </>
  ),
  search: (
    <>
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-4-4" />
    </>
  ),
  bell: (
    <>
      <path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" />
    </>
  ),
  upload: (
    <>
      <path d="M12 16V4M7 9l5-5 5 5" />
      <path d="M20 16v4H4v-4" />
    </>
  ),
  folder: (
    <>
      <path d="M3 6h6l2 2h10v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6Z" />
      <path d="M3 11h18" />
    </>
  ),
  spark: (
    <>
      <path d="m12 3-1.4 4.1A5.5 5.5 0 0 1 7.1 10L3 11.5l4.1 1.4a5.5 5.5 0 0 1 3.5 3.5L12 20.5l1.4-4.1a5.5 5.5 0 0 1 3.5-3.5l4.1-1.4-4.1-1.4a5.5 5.5 0 0 1-3.5-3.5L12 3Z" />
    </>
  ),
  arrow: (
    <>
      <path d="M5 12h14M13 6l6 6-6 6" />
    </>
  ),
  check: <path d="m5 12 4 4L19 6" />,
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
  alert: (
    <>
      <path d="M12 3 2.5 20h19L12 3Z" />
      <path d="M12 9v4M12 17h.01" />
    </>
  ),
  download: (
    <>
      <path d="M12 3v12M7 10l5 5 5-5" />
      <path d="M5 21h14" />
    </>
  ),
  chevron: <path d="m9 18 6-6-6-6" />,
  menu: (
    <>
      <path d="M4 7h16M4 12h16M4 17h16" />
    </>
  ),
  close: (
    <>
      <path d="m6 6 12 12M18 6 6 18" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 7h-5V2" />
      <path d="M19 15a8 8 0 1 1-1-9l2 1" />
    </>
  ),
  sun: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.42 1.42M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.42-1.42M17.66 6.34l1.41-1.41" />
    </>
  ),
  help: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M9.5 9a2.5 2.5 0 1 1 4 2c-1 .5-1.5 1-1.5 2M12 17h.01" />
    </>
  ),
  calendar: (
    <>
      <rect x="3" y="5" width="18" height="16" rx="3" />
      <path d="M7 3v4M17 3v4M3 11h18" />
    </>
  ),
  shield: (
    <>
      <path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6l8-3Z" />
      <path d="m8 12 3 3 5-5" />
    </>
  ),
};

function Icon({ name, size = 20 }: { name: string; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {icons[name]}
    </svg>
  );
}

const seedDocuments: DocumentItem[] = [];

type ApiRecord = Record<string, any>;
type JobProgress = {
  jobId: string;
  status: string;
  phase: string;
  completed: number;
  total: number;
  discovered: number;
  uploaded: number;
  unsupported: number;
  unsupportedFiles?: Array<{ relative_path: string; extension?: string; reason?: string }>;
  percent: number;
  error?: string;
};
const ACTIVE_JOB_STORAGE_KEY = "vanban-ai-active-job";

async function requestJson(url: string, options?: RequestInit): Promise<ApiRecord> {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error || `Máy chủ lỗi ${response.status}.`) as Error & { status?: number };
    error.status = response.status;
    throw error;
  }
  return data;
}
function mapReport(report: ApiRecord): DocumentItem[] {
  return (report.files || []).map((file: ApiRecord, id: number) => {
    const layout = file.diagnostics?.layout_ocr || {};
    const preview = layout.temporary_classification || {};
    const basis = preview.classification_basis || {};
    const fields = layout.field_candidates || {};
    const value = (field: ApiRecord) => String(field?.value || field?.candidate || "").trim();
    const parts = Array.isArray(preview.provisional_category_parts) ? preview.provisional_category_parts.filter(Boolean) : [];
    const type = String(basis.document_type_value || value(fields.document_type) || "Chưa xác định");
    const issuer = String(basis.issuer_value || value(fields.issuer) || "Chưa xác định");
    const source = String(file.source_path || file.relative_path || file.filename || `Tài liệu ${id + 1}`);
    const filenameFields = preview.filename_fields || {};
    const rawConfidence = Number(file.recognition_confidence_mean ?? layout.recognition_confidence_mean);
    return { id, name: source.split(/[\\/]/).pop() || source, sourcePath: String(file.source_path || ""), type, category: parts.join(" / ") || `${issuer} / ${type}`, issuer, number: value(fields.number) || "—", date: value(fields.date) || filenameFields.date || "—", status: String(file.ocr_status || file.status || "").toLowerCase().includes("error") ? "error" : type === "Chưa xác định" ? "review" : "classified", confidence: Number.isFinite(rawConfidence) ? Math.round(rawConfidence * 1000) / 10 : 0, pages: Number(file.pages || file.page_count || 0), summary: filenameFields.summary || filenameFields.summary_evidence || "Chưa có tóm tắt trong báo cáo.", content: file.recognized_text || "" } as DocumentItem;
  });
}

const navItems = [
  { id: "dashboard" as View, label: "Tổng quan", icon: "grid" },
  { id: "documents" as View, label: "Kho tài liệu", icon: "file" },
  { id: "classification" as View, label: "Phân loại", icon: "layers" },
  { id: "utilities" as View, label: "Góc làm việc", icon: "sun" },
  { id: "settings" as View, label: "Cấu hình", icon: "settings" },
];

const statusText = { classified: "Đã phân loại", review: "Cần rà soát", error: "Lỗi OCR" };

export default function App() {
  const [view, setView] = useState<View>("dashboard");
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const [category, setCategory] = useState("");
  const [expandedGroup, setExpandedGroup] = useState("");
  const [selected, setSelected] = useState<DocumentItem | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [jobProgress, setJobProgress] = useState<JobProgress | null>(null);
  const [toast, setToast] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [settingsSaved, setSettingsSaved] = useState(true);
  const [dark, setDark] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [notificationsRead, setNotificationsRead] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [filesById, setFilesById] = useState<Record<number, File>>({});
  const [activity, setActivity] = useState<string[]>([]);
  const [reportError, setReportError] = useState("");
  const [serverOnline, setServerOnline] = useState(false);
  const [updateInfo, setUpdateInfo] = useState<{status:string;current_version?:string;latest_version?:string}>({status:"CHECKING"});
  const [updating, setUpdating] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const folderRef = useRef<HTMLInputElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const processingRef = useRef(false);

  const filtered = useMemo(
    () =>
      documents.filter((doc) => {
        const haystack =
          `${doc.name} ${doc.type} ${doc.category} ${doc.issuer} ${doc.number}`.toLocaleLowerCase(
            "vi",
          );
        return (
          (!query || haystack.includes(query.toLocaleLowerCase("vi"))) &&
          (status === "all" || doc.status === status) &&
          (!category || doc.category === category || doc.category.startsWith(`${category} / `))
        );
      }),
    [documents, query, status, category],
  );

  const groups = useMemo(() => {
    const map = new Map<string, { count: number; review: number }>();
    documents.forEach((doc) => {
      const current = map.get(doc.category) || { count: 0, review: 0 };
      current.count++;
      if (doc.status !== "classified") current.review++;
      map.set(doc.category, current);
    });
    return [...map].map(([name, data]) => ({ name, ...data })).sort((a, b) => b.count - a.count);
  }, [documents]);
  const parentGroups = useMemo(() => {
    const tree = new Map<string, { count: number; review: number; children: Map<string, { count: number; review: number }> }>();
    documents.forEach((doc) => {
      const parts = doc.category.split(" / ").map((part) => part.trim()).filter(Boolean);
      const parent = parts[0] || "Khác";
      const parentEntry = tree.get(parent) || { count: 0, review: 0, children: new Map() };
      parentEntry.count++;
      if (doc.status !== "classified") parentEntry.review++;
      const childName = parts.slice(1).join(" / ") || "Chưa phân nhóm chi tiết";
      const child = parentEntry.children.get(childName) || { count: 0, review: 0 };
      child.count++;
      if (doc.status !== "classified") child.review++;
      parentEntry.children.set(childName, child);
      tree.set(parent, parentEntry);
    });
    return [...tree].map(([name, data]) => ({ name, ...data, children: [...data.children].map(([childName, child]) => ({ name: childName, ...child, path: `${name} / ${childName}` })).sort((a,b) => b.count-a.count) })).sort((a,b) => b.count-a.count);
  }, [documents]);

  const stats = {
    total: documents.length,
    classified: documents.filter((d) => d.status === "classified").length,
    review: documents.filter((d) => d.status === "review").length,
    error: documents.filter((d) => d.status === "error").length,
  };

  useEffect(() => setPage(1), [query, status, category, pageSize]);
  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        searchRef.current?.focus();
      }
      if (e.key === "Escape") {
        setSelected(null);
        setHelpOpen(false);
        setNotificationsOpen(false);
        setMobileOpen(false);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }, [dark]);
  useEffect(() => {
    if (!selected && !helpOpen) return;
    const previous = document.activeElement as HTMLElement | null;
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]');
    const focusable = () =>
      Array.from(
        dialog?.querySelectorAll<HTMLElement>('button, input, textarea, select, [tabindex="0"]') ||
          [],
      );
    focusable()[0]?.focus();
    const trap = (event: KeyboardEvent) => {
      if (event.key !== "Tab") return;
      const elements = focusable();
      const first = elements[0],
        last = elements[elements.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener("keydown", trap);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", trap);
      document.body.style.overflow = overflow;
      previous?.focus();
    };
  }, [selected?.id, helpOpen]);
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(""), 3500);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const notify = (message: string) => setToast(message);
  const goTo = (next: View) => {
    setView(next);
    setMobileOpen(false);
    setNotificationsOpen(false);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
  const openDocuments = (nextStatus = "all", nextCategory = "") => {
    setQuery("");
    setStatus(nextStatus);
    setCategory(nextCategory);
    goTo("documents");
  };

  async function loadReport() {
    try {
      const health = await requestJson("/api/health", { cache: "no-store" });
      if (health.status !== "ok") throw new Error("API OCR không tương thích.");
      const report = await requestJson("/api/report", { cache: "no-store" });
      if (!Array.isArray(report.files)) throw new Error("Báo cáo không có danh sách tài liệu hợp lệ.");
      setDocuments(mapReport(report)); setServerOnline(true); setReportError("");
      setActivity(report.files.slice(-5).map((f: ApiRecord) => `${f.relative_path || f.filename || "Tài liệu"}: ${f.status || f.ocr_status || "Đã xử lý"}`));
      return true;
    } catch (error) { setServerOnline(false); setReportError(error instanceof Error ? error.message : "Không kết nối được máy chủ."); return false; }
  }
  async function trackJob(jobId: string, fallbackTotal = 0) {
    let failures = 0;
    processingRef.current = true;
    setProcessing(true);

    while (true) {
      try {
        const job = await requestJson(
          `/api/status/${encodeURIComponent(jobId)}`,
          { cache: "no-store" },
        );
        failures = 0;
        const phase = String(job.progress?.phase || "ocr");
        const total = Math.max(0, Number(job.progress?.total ?? job.total_files ?? fallbackTotal));
        const completed = Math.min(total || Number.MAX_SAFE_INTEGER, Math.max(0, Number(job.progress?.completed ?? job.processed_files ?? 0)));
        const ratio = total > 0 ? Math.min(1, completed / total) : 0;
        const percent = phase === "completed"
          ? 100
          : phase === "classification"
            ? 95 + ratio * 5
            : ratio * 95;
        const status = String(job.status || "running");
        const uploaded = Math.max(0, Number(job.uploaded_files ?? fallbackTotal));
        const discovered = Math.max(0, Number(job.progress?.discovered ?? uploaded ?? fallbackTotal));

        setJobProgress((current) => ({
          jobId,
          status,
          phase,
          completed,
          total,
          discovered,
          uploaded,
          unsupported: Math.max(0, Number(job.progress?.unsupported ?? job.unsupported_file_count ?? current?.unsupported ?? 0)),
          unsupportedFiles: Array.isArray(job.unsupported_files) ? job.unsupported_files : current?.unsupportedFiles,
          percent: Math.max(current?.jobId === jobId ? current.percent : 0, Math.min(100, Math.round(percent))),
          error: job.error ? String(job.error) : undefined,
        }));

        if (["completed", "completed_with_errors"].includes(status)) {
          await loadReport();
          try { localStorage.removeItem(ACTIVE_JOB_STORAGE_KEY); } catch { /* storage may be disabled */ }
          processingRef.current = false;
          setProcessing(false);
          return;
        }
        if (["failed", "error", "interrupted"].includes(status)) {
          processingRef.current = false;
          setProcessing(false);
          return;
        }
        processingRef.current = true;
        setProcessing(true);
      } catch (error) {
        if ((error as Error & { status?: number }).status === 404 && failures >= 2) {
          setJobProgress((current) => current ? {
            ...current,
            status: "interrupted",
            error: "Máy chủ không còn tìm thấy hồ sơ của lô này. Tiến độ đã ngừng đồng bộ.",
          } : current);
          processingRef.current = false;
          setProcessing(false);
          return;
        }
        failures += 1;
        setJobProgress((current) => current ? {
          ...current,
          status: "reconnecting",
          error: "Mất kết nối tạm thời. Tiến độ được giữ lại và đang thử kết nối lại…",
        } : {
          jobId,
          status: "reconnecting",
          phase: "ocr",
          completed: 0,
          total: fallbackTotal,
          discovered: fallbackTotal,
          uploaded: fallbackTotal,
          unsupported: 0,
          percent: 0,
          error: "Mất kết nối tạm thời. Tiến độ được giữ lại và đang thử kết nối lại…",
        });
        processingRef.current = true;
        setProcessing(true);
        const delay = Math.min(1000 * 2 ** Math.min(failures, 4), 10000);
        await new Promise((resolve) => window.setTimeout(resolve, delay));
      }
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
    }
  }

  useEffect(() => { void loadReport(); }, []);
  useEffect(() => {
    let savedJobId = "";
    try { savedJobId = localStorage.getItem(ACTIVE_JOB_STORAGE_KEY) || ""; } catch { /* storage may be disabled */ }
    if (!savedJobId) return;
    setJobProgress({
      jobId: savedJobId,
      status: "reconnecting",
      phase: "ocr",
      completed: 0,
      total: 0,
      discovered: 0,
      uploaded: 0,
      unsupported: 0,
      percent: 0,
      error: "Đang khôi phục trạng thái lô xử lý…",
    });
    void trackJob(savedJobId);
  }, []);
  useEffect(() => { void requestJson("/api/update/status").then((value: ApiRecord) => setUpdateInfo(value as {status:string;current_version?:string;latest_version?:string})).catch(() => setUpdateInfo({status:"CHECK_FAILED"})); }, []);
  async function installUpdate() {
    setUpdating(true);
    try { const result = await requestJson("/api/update/install", {method:"POST"}); setUpdateInfo({status:result.status,current_version:updateInfo.current_version,latest_version:updateInfo.latest_version}); notify(result.restarting ? "Đã cập nhật. Máy chủ đang khởi động lại." : "Không có bản cập nhật cần cài."); }
    catch { notify("Cập nhật chưa thành công. Vui lòng kiểm tra kết nối và thử lại."); }
    finally { setUpdating(false); }
  }

  async function processFiles(list: FileList | File[]) {
    if (processingRef.current) return;
    const files = Array.from(list);
    if (!files.length) { notify("Thư mục hoặc vùng chọn không có tệp."); return; }
    processingRef.current = true;
    setProcessing(true);
    setJobProgress({
      jobId: "",
      status: "uploading",
      phase: "upload",
      completed: 0,
      total: files.length,
      discovered: files.length,
      uploaded: 0,
      unsupported: 0,
      percent: 0,
    });
    let jobId = "";
    try {
      const form = new FormData();
      form.append("expected_files", String(files.length));
      files.forEach(f => form.append("files", f, (f as File & {webkitRelativePath?: string}).webkitRelativePath || f.name));
      const accepted = await requestJson("/api/upload", { method: "POST", body: form });
      if (!accepted.job_id) throw new Error("Máy chủ không trả mã tác vụ.");
      jobId = String(accepted.job_id);
      const uploaded = Number(accepted.uploaded_files ?? files.length);
      if (uploaded !== files.length) {
        throw new Error(`Đã chọn ${files.length} tệp nhưng máy chủ chỉ nhận ${uploaded}; lô chưa được xử lý.`);
      }
      try { localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, jobId); } catch { /* storage may be disabled */ }
      setJobProgress({
        jobId,
        status: "running",
        phase: "ocr",
        completed: 0,
        total: files.length,
        discovered: uploaded,
        uploaded,
        unsupported: 0,
        percent: 0,
      });
      await trackJob(jobId, files.length);
    } catch (error) {
      const message = error instanceof Error ? error.message : "Không thể xử lý tệp.";
      processingRef.current = false;
      setProcessing(false);
      setJobProgress((current) => ({
        jobId: jobId || current?.jobId || "",
        status: "failed",
        phase: current?.phase || "upload",
        completed: current?.completed || 0,
        total: current?.total || files.length,
        discovered: current?.discovered || files.length,
        uploaded: current?.uploaded || 0,
        unsupported: current?.unsupported || 0,
        percent: current?.percent || 0,
        error: message,
      }));
      notify(message);
    } finally {
      if (fileRef.current) fileRef.current.value = "";
      if (folderRef.current) folderRef.current.value = "";
    }
  }

  async function resumeJob() {
    if (!jobProgress || processingRef.current) return;
    processingRef.current = true;
    setProcessing(true);
    setJobProgress((current) => current ? {
      ...current,
      status: "reconnecting",
      error: "Đang tiếp tục lô đã lưu; các tệp OCR xong sẽ được dùng lại từ bộ nhớ đệm…",
    } : current);
    try {
      const accepted = await requestJson(
        `/api/resume/${encodeURIComponent(jobProgress.jobId)}`,
        { method: "POST" },
      );
      const nextJobId = String(accepted.job_id || "");
      if (!nextJobId) throw new Error("Máy chủ không tạo được lô tiếp tục.");
      try { localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, nextJobId); } catch { /* storage may be disabled */ }
      const uploaded = Number(accepted.uploaded_files ?? jobProgress.uploaded);
      setJobProgress({
        ...jobProgress,
        jobId: nextJobId,
        status: "running",
        phase: "ocr",
        completed: 0,
        total: jobProgress.total,
        discovered: uploaded,
        uploaded,
        percent: 0,
        error: undefined,
      });
      await trackJob(nextJobId, jobProgress.total);
    } catch (error) {
      const message = error instanceof Error ? error.message : "Không thể tiếp tục lô xử lý.";
      processingRef.current = false;
      setProcessing(false);
      setJobProgress((current) => current ? { ...current, status: "interrupted", error: message } : current);
      notify(message);
    }
  }

  function downloadDocument(doc: DocumentItem) {
    const original = filesById[doc.id];
    const url = URL.createObjectURL(
      original || new Blob([doc.content], { type: "text/plain;charset=utf-8" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = original ? doc.name : `${doc.name.replace(/\.[^.]+$/, "")}_noi_dung_mau.txt`;
    a.click();
    URL.revokeObjectURL(url);
  }

  function confirmDocument() {
    if (!selected) return;
    if (
      !selected.type.trim() ||
      !selected.issuer.trim() ||
      !selected.category.trim() ||
      selected.type === "Chưa xác định" ||
      selected.issuer === "Chưa xác định"
    ) {
      notify("Vui lòng nhập loại văn bản, cơ quan và nhóm phân loại.");
      return;
    }
    setDocuments((current) =>
      current.map((doc) => (doc.id === selected.id ? { ...selected, status: "classified" } : doc)),
    );
    setActivity((current) => [`Đã xác nhận tài liệu ${selected.name}.`, ...current]);
    setNotificationsRead(false);
    setSelected(null);
    notify("Đã lưu thông tin và xác nhận tài liệu.");
  }

  function exportCsv() {
    const rows = [
      ["Tên tài liệu", "Loại", "Nhóm", "Cơ quan", "Số/Ký hiệu", "Ngày", "Trạng thái"],
      ...filtered.map((d) => [
        d.name,
        d.type,
        d.category,
        d.issuer,
        d.number,
        d.date,
        statusText[d.status],
      ]),
    ];
    const csv = rows
      .map((row) => row.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(","))
      .join("\r\n");
    const url = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `vanban_ai_${new Date().toISOString().slice(0, 10)}.csv`;
    anchor.click();
    URL.revokeObjectURL(url);
    notify(`Đã xuất ${filtered.length} tài liệu ra CSV.`);
  }

  const title = navItems.find((item) => item.id === view)?.label;
  const maxPage = Math.max(1, Math.ceil(filtered.length / pageSize));
  const paged = filtered.slice((page - 1) * pageSize, page * pageSize);

  return (
    <div className="app-shell">
      <input
        ref={fileRef}
        className="sr-only"
        type="file"
        multiple
        onChange={(e) => e.target.files && processFiles(e.target.files)}
      />
      <input
        ref={folderRef}
        className="sr-only"
        type="file"
        multiple
        {...({ webkitdirectory: "" } as React.InputHTMLAttributes<HTMLInputElement>)}
        onChange={(e) => e.target.files && processFiles(e.target.files)}
      />

      <aside className={`sidebar ${mobileOpen ? "open" : ""}`}>
        <button className="brand" onClick={() => goTo("dashboard")} aria-label="Về trang tổng quan">
          <SystemLogo />
          <span className="brand-copy">
            <strong>VĂN BẢN AI</strong>
            <small>Document Intelligence</small>
          </span>
        </button>
        <div className="workspace-label">KHÔNG GIAN LÀM VIỆC</div>
        <nav className="primary-nav" aria-label="Điều hướng chính">
          {navItems.map((item) => (
            <button
              key={item.id}
              className={view === item.id ? "active" : ""}
              onClick={() => (item.id === "documents" ? openDocuments() : goTo(item.id))}
            >
              <Icon name={item.icon} />
              <span>{item.label}</span>
              {item.id === "documents" && <em>{documents.length}</em>}
            </button>
          ))}
        </nav>
        <div className="sidebar-divider" />
        <button className="help-link" onClick={() => setHelpOpen(true)}>
          <Icon name="help" />
          <span>Hướng dẫn sử dụng</span>
          <Icon name="arrow" size={16} />
        </button>
        <div className="sidebar-spacer" />
        <div className="engine-card">
          <div className="engine-row">
            <span className={`live-dot ${serverOnline ? "" : "offline"}`} />
            <div>
              <strong>Hệ thống Văn bản AI</strong>
              <small>{serverOnline ? "Đồng bộ từ máy chủ" : reportError || "Đang kết nối máy chủ"}</small>
            </div>
          </div>
          <div className="engine-meter">
            <span style={{ width: serverOnline ? "100%" : "0%" }} />
          </div>
          <div className="engine-foot">
            <span>OCR {serverOnline ? "đã kết nối" : "ngoại tuyến"}</span>
            <span>{serverOnline ? "LIVE" : "OFFLINE"}</span>
          </div>
        </div>
        <button className="profile-card" onClick={() => goTo("settings")}>
          <span className="avatar">QT</span>
          <span>
            <strong>Quản trị viên</strong>
            <small>System admin</small>
          </span>
          <Icon name="chevron" size={16} />
        </button>
      </aside>

      {mobileOpen && (
        <button className="scrim" aria-label="Đóng menu" onClick={() => setMobileOpen(false)} />
      )}

      <main>
        <header className="topbar">
          <button className="mobile-menu" onClick={() => setMobileOpen(true)} aria-label="Mở menu">
            <Icon name="menu" />
          </button>
          <div className="page-title">
            <span>
              Không gian làm việc <Icon name="chevron" size={13} />
            </span>
            <h1>{title}</h1>
          </div>
          <div className="global-search">
            <Icon name="search" size={18} />
            <input
              ref={searchRef}
              aria-label="Tìm kiếm nhanh"
              placeholder="Tìm kiếm tài liệu..."
              onFocus={() => {
                if (view !== "documents") openDocuments();
              }}
              value={view === "documents" ? query : ""}
              onChange={(e) => setQuery(e.target.value)}
            />
            <kbd>⌘ K</kbd>
          </div>
          <div className="header-actions">
            <button
              aria-label="Đổi giao diện sáng tối"
              aria-pressed={dark}
              onClick={() => setDark(!dark)}
            >
              <Icon name="sun" />
            </button>
            <button
              aria-label="Thông báo"
              aria-expanded={notificationsOpen}
              className="notification"
              onClick={() => {
                setNotificationsOpen(!notificationsOpen);
                setNotificationsRead(true);
              }}
            >
              <Icon name="bell" />
              {!notificationsRead && <i />}
            </button>
            <button
              className="header-avatar"
              aria-label="Cấu hình tài khoản"
              onClick={() => goTo("settings")}
            >
              QT
            </button>
          </div>
          {notificationsOpen && (
            <div className="notification-panel">
              <header>
                <strong>Thông báo</strong>
                <span>{activity.length} hoạt động</span>
              </header>
              {activity.slice(0, 5).map((item, i) => (
                <button
                  key={`${i}-${item}`}
                  onClick={() => openDocuments(i === 0 ? "review" : "all")}
                >
                  <span className="notice-icon">
                    <Icon name="file" size={17} />
                  </span>
                  <span>
                    {item}
                    <small>Trong phiên làm việc này</small>
                  </span>
                  <Icon name="chevron" size={14} />
                </button>
              ))}
            </div>
          )}
        </header>

        {jobProgress && (
          <section
            className={`processing-card global-progress-card ${processing ? "is-active" : ""}`}
            role="status"
            aria-live="polite"
          >
            <div className="processing-icon">
              <Icon name={processing ? "spark" : jobProgress.status === "completed" || jobProgress.status === "completed_with_errors" ? "check" : "alert"} />
            </div>
            <div className="processing-summary">
              <strong>
                {jobProgress.status === "uploading" ? "Đang tải toàn bộ tệp lên" :
                  jobProgress.status === "reconnecting" ? "Đang kết nối lại tác vụ" :
                    jobProgress.status === "interrupted" || jobProgress.status === "failed" || jobProgress.status === "error" ? "Tác vụ bị gián đoạn" :
                      jobProgress.status === "completed_with_errors" ? "Đã hoàn tất, có tệp cần rà soát" :
                        jobProgress.status === "completed" ? "Đã phân loại xong" :
                          jobProgress.phase === "classification" ? "Đang phân loại tài liệu" : "Đang đọc và nhận dạng tài liệu"}
              </strong>
              <span>
                {jobProgress.completed} / {jobProgress.total || "…"} tệp được hỗ trợ
                {jobProgress.discovered > 0 ? ` · đã quét ${jobProgress.discovered} tệp` : ""}
              </span>
            </div>
            <b>{jobProgress.percent}%</b>
            <div className="progress" aria-label={`Tiến độ ${jobProgress.percent}%`}>
              <i style={{ width: `${jobProgress.percent}%` }} />
            </div>
            <div className="processing-detail">
              <span>Đã nhận lên máy chủ: {jobProgress.uploaded} tệp</span>
              {jobProgress.unsupported > 0 && (
                <span className="unsupported-count">Chưa hỗ trợ: {jobProgress.unsupported} tệp (được ghi vào danh sách kiểm kê)</span>
              )}
              {jobProgress.error && <span className="processing-error">{jobProgress.error}</span>}
            </div>
            {Boolean(jobProgress.unsupportedFiles?.length) && (
              <details className="unsupported-files">
                <summary>Xem danh sách tệp chưa được phân loại</summary>
                <ul>
                  {jobProgress.unsupportedFiles?.map((file, index) => (
                    <li key={`${file.relative_path}-${index}`}>
                      <strong>{file.relative_path}</strong>{file.reason ? ` — ${file.reason}` : ""}
                    </li>
                  ))}
                </ul>
              </details>
            )}
            <div className="processing-actions">
              {!["running", "uploading", "reconnecting"].includes(jobProgress.status) &&
                jobProgress.jobId &&
                !["completed", "completed_with_errors"].includes(jobProgress.status) && (
                  <button type="button" onClick={() => void resumeJob()} disabled={processing}>
                    Tiếp tục xử lý phần còn lại
                  </button>
                )}
              {!["running", "uploading", "reconnecting"].includes(jobProgress.status) && (
                <button type="button" className="quiet-action" onClick={() => setJobProgress(null)}>
                  Ẩn thông báo
                </button>
              )}
            </div>
          </section>
        )}

        <div className="content">
          {view === "dashboard" && (
            <section className="view dashboard-view">
              <div className="hero-row">
                <div>
                  <div className="eyebrow">
                    <span />
                    <span>SẴN SÀNG CHO MỘT NGÀY HIỆU QUẢ</span>
                  </div>
                  <h2>
                    Xin chào, Quản trị viên<span className="greeting-dot">.</span>
                  </h2>
                  <p>Mọi tài liệu trong tầm tay. Mọi công việc trong tầm kiểm soát.</p>
                </div>
                <div className="today-widget">
                  <LiveClock />
                  <div className="date-card">
                    <Icon name="calendar" size={18} />
                    <strong>
                      {new Intl.DateTimeFormat("vi-VN", {
                        day: "2-digit",
                        month: "long",
                        year: "numeric",
                      }).format(new Date())}
                    </strong>
                  </div>
                </div>
              </div>

              <div className="overview-widgets">
                <section className="welcome-banner">
                  <div className="banner-copy">
                    <span className="banner-kicker">
                      <Icon name="spark" size={14} /> DOCUMENT INTELLIGENCE
                    </span>
                    <h3>
                      Tài liệu gọn gàng.
                      <br />
                      Công việc nhẹ nhàng.
                    </h3>
                    <p>Tiếp nhận, tổ chức và quản lý văn bản trên một không gian duy nhất.</p>
                    <button onClick={() => fileRef.current?.click()}>
                      Bắt đầu với tài liệu mới <Icon name="arrow" size={17} />
                    </button>
                  </div>
                  <div className="banner-art" aria-hidden="true">
                    <div className="art-orbit" />
                    <div className="paper paper-back" />
                    <div className="paper paper-front">
                      <div className="paper-top">
                        <SystemLogo size={25} />
                        <i />
                        <b>VĂN BẢN</b>
                      </div>
                      <div className="paper-lines">
                        <i />
                        <i />
                        <i />
                        <i />
                      </div>
                      <div className="paper-stamp">
                        <Icon name="check" size={18} />
                        <span>SẮP XẾP THÔNG MINH</span>
                      </div>
                    </div>
                    <div className="art-badge badge-one">
                      <span>
                        <Icon name="shield" size={18} />
                      </span>
                      Riêng tư & an toàn
                    </div>
                    <div className="art-badge badge-two">
                      <span>
                        <Icon name="layers" size={18} />
                      </span>
                      Quản lý tập trung
                    </div>
                    <i className="art-spark s1" />
                    <i className="art-spark s2" />
                  </div>
                </section>
                <WeatherCard />
              </div>

              <div className="workspace-shortcuts">
                <span>
                  <ToolIcon name="sun" size={17} />
                  <strong>Góc làm việc</strong>
                  <small>Một ngày thật hiệu quả</small>
                </span>
                <div>
                  <button onClick={() => openDocuments("review")}>
                    <Icon name="check" size={15} />
                    Rà soát tài liệu
                  </button>
                  <button
                    onClick={() => {
                      goTo("utilities");
                      window.setTimeout(
                        () =>
                          document
                            .getElementById("focus-tool")
                            ?.scrollIntoView({ behavior: "smooth", block: "center" }),
                        0,
                      );
                    }}
                  >
                    <ToolIcon name="clock" size={15} />
                    Tập trung 25′
                  </button>
                  <button onClick={() => goTo("utilities")}>
                    <Icon name="calendar" size={15} />
                    Lịch & tiện ích
                    <Icon name="arrow" size={14} />
                  </button>
                </div>
              </div>

              <div className="stat-grid">
                {[
                  ["Tổng tài liệu", stats.total, "file", "Trong không gian", "blue"],
                  [
                    "Đã phân loại",
                    stats.classified,
                    "check",
                    `${Math.round((stats.classified / stats.total) * 100)}%`,
                    "green",
                  ],
                  ["Cần rà soát", stats.review, "clock", "Chờ xác nhận", "amber"],
                  ["Lỗi nhận dạng", stats.error, "alert", "Cần xử lý", "red"],
                ].map(([label, value, icon, change, color]) => (
                  <button
                    className={`stat-card ${color}`}
                    key={String(label)}
                    onClick={() =>
                      openDocuments(
                        color === "blue"
                          ? "all"
                          : color === "green"
                            ? "classified"
                            : color === "amber"
                              ? "review"
                              : "error",
                      )
                    }
                  >
                    <div className="stat-top">
                      <span className="stat-icon">
                        <Icon name={String(icon)} />
                      </span>
                      <span className="trend">{change}</span>
                    </div>
                    <strong>{String(value).padStart(2, "0")}</strong>
                    <p>{label}</p>
                    <div className="mini-chart">
                      <i />
                      <i />
                      <i />
                      <i />
                      <i />
                      <i />
                      <i />
                    </div>
                  </button>
                ))}
              </div>

              <div className="dashboard-grid">
                <section
                  className={`intake-card ${dragging ? "dragging" : ""}`}
                  onDragEnter={(e) => {
                    e.preventDefault();
                    setDragging(true);
                  }}
                  onDragOver={(e) => e.preventDefault()}
                  onDragLeave={() => setDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragging(false);
                    processFiles(e.dataTransfer.files);
                  }}
                >
                  <div className="section-heading">
                    <div>
                      <h3>Tiếp nhận tài liệu</h3>
                      <span>Thêm tài liệu để bắt đầu quản lý</span>
                    </div>
                    <span className="ai-badge">
                      <Icon name="upload" size={14} /> NHẬP NHANH
                    </span>
                  </div>
                  <div className="drop-surface">
                    <div className="upload-visual">
                      <span>
                        <Icon name="upload" size={28} />
                      </span>
                      <i />
                      <i />
                    </div>
                    <h4>Kéo & thả tài liệu vào đây</h4>
                    <p>Chọn thư mục để quét cả tệp trong mọi thư mục con; định dạng chưa hỗ trợ sẽ được liệt kê riêng.</p>
                    <div className="upload-buttons">
                      <button className="primary-btn" onClick={() => fileRef.current?.click()}>
                        <Icon name="upload" size={18} /> Chọn tài liệu
                      </button>
                      <button className="secondary-btn" onClick={() => folderRef.current?.click()}>
                        <Icon name="folder" size={18} /> Chọn thư mục
                      </button>
                    </div>
                  </div>
                  <div className="workflow">
                    {["Tiếp nhận", "Rà soát", "Phân loại", "Hoàn tất"].map((step, index) => (
                      <div key={step}>
                        <span>{index + 1}</span>
                        <p>
                          <strong>{step}</strong>
                          <small>
                            {
                              [
                                "Chọn tài liệu",
                                "Kiểm tra thông tin",
                                "Sắp xếp theo nhóm",
                                "Xác nhận kết quả",
                              ][index]
                            }
                          </small>
                        </p>
                        {index < 3 && <i />}
                      </div>
                    ))}
                  </div>
                </section>

                <section className="category-card">
                  <div className="section-heading">
                    <div>
                      <h3>Phân bổ tài liệu</h3>
                      <span>Tổng hợp theo trạng thái xử lý</span>
                    </div>
                    <button aria-label="Xem nhóm phân loại" onClick={() => goTo("classification")}>
                      <Icon name="arrow" size={18} />
                    </button>
                  </div>
                  <div className="donut-wrap">
                    <div
                      className="donut"
                      style={
                        {
                          "--classified": `${(stats.classified / stats.total) * 100}%`,
                          "--review": `${((stats.classified + stats.review) / stats.total) * 100}%`,
                        } as React.CSSProperties
                      }
                    >
                      <div>
                        <strong>{String(stats.total).padStart(2, "0")}</strong>
                        <span>Tổng tài liệu</span>
                      </div>
                    </div>
                    <div className="donut-legend">
                      <p>
                        <i className="dot violet" />
                        <span>Đã phân loại</span>
                        <strong>{stats.classified}</strong>
                      </p>
                      <p>
                        <i className="dot cyan" />
                        <span>Cần rà soát</span>
                        <strong>{stats.review}</strong>
                      </p>
                      <p>
                        <i className="dot pale" />
                        <span>Lỗi OCR</span>
                        <strong>{stats.error}</strong>
                      </p>
                    </div>
                  </div>
                  <div className="category-list">
                    {parentGroups.slice(0, 2).map((group, index) => (
                      <button
                        key={group.name}
                        onClick={() => {
                          openDocuments("all", group.name);
                        }}
                      >
                        <span className={`category-icon c${index}`}>
                          <Icon
                            name={index === 0 ? "file" : index === 1 ? "layers" : "folder"}
                            size={17}
                          />
                        </span>
                        <span>
                          <strong>{group.name.split(" / ")[0]}</strong>
                          <small>{group.children.length} nhóm con</small>
                        </span>
                        <b>{group.count}</b>
                        <Icon name="chevron" size={14} />
                      </button>
                    ))}
                  </div>
                </section>
              </div>

              <section className="recent-card">
                <div className="section-heading">
                  <div>
                    <h3>
                      Tài liệu gần đây <b className="count-badge">{documents.length}</b>
                    </h3>
                    <span>Các tài liệu mới nhất trong không gian của bạn</span>
                  </div>
                  <button onClick={() => openDocuments()}>
                    Xem tất cả <Icon name="arrow" size={15} />
                  </button>
                </div>
                <DocumentTable documents={documents.slice(0, 5)} onSelect={setSelected} />
              </section>
            </section>
          )}

          {view === "documents" && (
            <section className="view">
              <div className="view-header">
                <div>
                  <span className="eyebrow simple">TRUNG TÂM DỮ LIỆU</span>
                  <h2>Kho tài liệu</h2>
                  <p>Tìm kiếm, rà soát và quản lý toàn bộ tài liệu đã nhận dạng.</p>
                </div>
                <button className="primary-btn" onClick={() => fileRef.current?.click()}>
                  <Icon name="upload" size={18} /> Thêm tài liệu
                </button>
              </div>
              <section className="data-card">
                <div className="data-toolbar">
                  <label className="search-field">
                    <Icon name="search" size={18} />
                    <input
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      placeholder="Tìm theo tên, loại, cơ quan hoặc số ký hiệu..."
                    />
                  </label>
                  <select
                    value={status}
                    onChange={(e) => setStatus(e.target.value)}
                    aria-label="Lọc trạng thái"
                  >
                    <option value="all">Tất cả trạng thái</option>
                    <option value="classified">Đã phân loại</option>
                    <option value="review">Cần rà soát</option>
                    <option value="error">Lỗi OCR</option>
                  </select>
                  <button className="secondary-btn" onClick={exportCsv}>
                    <Icon name="download" size={17} /> Xuất CSV
                  </button>
                </div>
                {category && (
                  <div className="filter-chip">
                    Đang lọc: <strong>{category}</strong>
                    <button onClick={() => setCategory("")}>
                      <Icon name="close" size={14} />
                    </button>
                  </div>
                )}
                <DocumentTable documents={paged} onSelect={setSelected} />
                <div className="table-footer">
                  <span>
                    Hiển thị {filtered.length ? (page - 1) * pageSize + 1 : 0}–
                    {Math.min(page * pageSize, filtered.length)} trong {filtered.length} tài liệu
                  </span>
                  <div>
                    <button disabled={page === 1} onClick={() => setPage(page - 1)}>
                      Trước
                    </button>
                    <b>
                      {page} / {maxPage}
                    </b>
                    <button disabled={page === maxPage} onClick={() => setPage(page + 1)}>
                      Tiếp
                    </button>
                  </div>
                </div>
              </section>
            </section>
          )}

          {view === "classification" && (
            <section className="view">
              <div className="view-header">
                <div>
                  <span className="eyebrow simple">CẤU TRÚC TRI THỨC</span>
                  <h2>Nhóm phân loại</h2>
                  <p>Khám phá và quản lý các nhóm tài liệu trong không gian của bạn.</p>
                </div>
                    <div className="confidence-pill">
                  <Icon name="spark" size={16} />
                  <span>Độ tin cậy trung bình</span>
                  <strong>
                    {(
                      documents
                        .filter((d) => d.confidence > 0)
                        .reduce((sum, d) => sum + d.confidence, 0) /
                      Math.max(1, documents.filter((d) => d.confidence > 0).length)
                    ).toFixed(1)}
                    %
                  </strong>
                </div>
              </div>
              <div className="classification-grid">
                {parentGroups.map((group, index) => {
                  const percentage = Math.max(8, Math.round((group.count / Math.max(1, documents.length)) * 100));
                  const expanded = expandedGroup === group.name;
                  return <article className={`classification-group ${expanded ? "expanded" : ""}`} key={group.name}>
                    <button className="group-card" aria-expanded={expanded} onClick={() => setExpandedGroup(expanded ? "" : group.name)}>
                      <div className={`group-icon g${index % 4}`}><Icon name={index % 2 ? "layers" : "file"} /></div>
                      <span className="group-arrow"><Icon name={expanded ? "close" : "chevron"} size={18} /></span>
                      <h3>{group.name}</h3><p>{group.children.length} nhóm con</p>
                      <div className="group-bar"><i style={{ width: `${percentage}%` }} /></div>
                      <footer><span><strong>{group.count}</strong> tài liệu</span><span>{group.review ? `${group.review} cần rà soát` : "Đã hoàn tất"}</span></footer>
                    </button>
                    {expanded && <div className="group-children">{group.children.map(child => <button key={child.path} onClick={() => openDocuments("all", child.path)}><span>{child.name}</span><small>{child.count} tài liệu</small><Icon name="arrow" size={15}/></button>)}</div>}
                  </article>;
                })}
              </div>
            </section>
          )}

          <section className="view utilities-view" hidden={view !== "utilities"}>
            <div className="view-header">
              <div>
                <span className="eyebrow simple">KHÔNG GIAN CỦA RIÊNG BẠN</span>
                <h2>
                  Một nhịp làm việc tốt hơn<span className="greeting-dot">.</span>
                </h2>
                <p>Giữ sự tập trung, sắp xếp công việc và dành thời gian cho điều quan trọng.</p>
              </div>
              <LiveClock />
            </div>
            <div className="tools-grid">
              <FocusTimer />
              <SessionTasks />
              <MiniCalendar />
              <BrandCard />
            </div>
            <p className="utilities-note">
              <Icon name="shield" size={14} /> Các tiện ích chạy trên trình duyệt. Công việc và bộ
              đếm chỉ giữ trong phiên hiện tại.
            </p>
          </section>

          {view === "settings" && (
            <section className="view">
              <div className="view-header">
                <div>
                  <span className="eyebrow simple">CÁ NHÂN HÓA HỆ THỐNG</span>
                  <h2>Cấu hình</h2>
                  <p>Cá nhân hóa giao diện và tìm hiểu không gian trải nghiệm.</p>
                </div>
              </div>
              <div className="settings-layout">
                <section className="settings-panel">
                  <header>
                    <span>
                      <Icon name="settings" />
                    </span>
                    <div>
                      <h3>Hiển thị danh sách</h3>
                      <p>Tùy chỉnh cách trình bày dữ liệu trong phiên này.</p>
                    </div>
                  </header>
                  <div className="setting-row">
                    <div>
                      <strong>Số tài liệu mỗi trang</strong>
                      <small>Áp dụng cho bảng kho tài liệu.</small>
                    </div>
                    <select
                      value={pageSize}
                      onChange={(e) => {
                        setPageSize(Number(e.target.value));
                        setSettingsSaved(false);
                      }}
                    >
                      <option>5</option>
                      <option>10</option>
                      <option>25</option>
                      <option>50</option>
                      <option>100</option>
                    </select>
                  </div>
                  <footer>
                    <span>
                      {settingsSaved ? "Đã áp dụng cho phiên này." : "Các thay đổi chưa được lưu."}
                    </span>
                    <button
                      className="primary-btn"
                      onClick={() => {
                        setSettingsSaved(true);
                        notify("Đã lưu cấu hình hiển thị.");
                      }}
                    >
                      Lưu thay đổi
                    </button>
                  </footer>
                </section>
                <section className="settings-panel system-panel">
                  <header>
                    <span>
                      <Icon name="spark" />
                    </span>
                    <div>
                      <h3>Thông tin hệ thống</h3>
                      <p>Thông tin minh bạch về các tính năng hiện có.</p>
                    </div>
                  </header>
                  <dl>
                    <div>
                      <dt>OCR Engine</dt>
                      <dd>{serverOnline ? "Đã kết nối" : "Ngoại tuyến"}</dd>
                    </div>
                    <div>
                      <dt>Phiên bản máy khách</dt>
                      <dd>{updateInfo.current_version || "Đang kiểm tra…"}{updateInfo.status === "UPDATE_AVAILABLE" && updateInfo.latest_version ? ` → ${updateInfo.latest_version}` : ""}</dd>
                    </div>
                    <div>
                      <dt>Mô hình nhận dạng</dt>
                      <dd>PP-DocLayout · Tesseract · PP-OCRv5 · VietOCR</dd>
                    </div>
                    <div>
                      <dt>Định dạng dữ liệu</dt>
                      <dd>UTF-8 · Lưu trong phiên</dd>
                    </div>
                  </dl>
                  <footer>
                    <span>OCR/AI cần dịch vụ kết nối riêng.</span>
                    <div className="system-actions">
                      {updateInfo.status === "UPDATE_AVAILABLE" && <button className="primary-btn" disabled={updating} onClick={() => void installUpdate()}>{updating ? "Đang cập nhật…" : "Cập nhật ngay"}</button>}
                      <button className="secondary-btn" onClick={() => setHelpOpen(true)}><Icon name="help" size={17} /> Tìm hiểu thêm</button>
                    </div>
                  </footer>
                </section>
              </div>
            </section>
          )}
        </div>
      </main>

      {selected && (
        <div
          className="modal-backdrop"
          onMouseDown={(e) => e.target === e.currentTarget && setSelected(null)}
        >
          <div
            className="detail-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="detail-title"
          >
            <header>
              <div className="modal-file-icon">
                <Icon name="file" />
              </div>
              <div>
                <span>CHI TIẾT & RÀ SOÁT TÀI LIỆU</span>
                <h2 id="detail-title">{selected.name}</h2>
              </div>
              <button autoFocus onClick={() => setSelected(null)} aria-label="Đóng">
                <Icon name="close" />
              </button>
            </header>
            <div className="modal-body">
              <div className="detail-summary">
                <span className={`status ${selected.status}`}>{statusText[selected.status]}</span>
                <span>
                  {selected.confidence
                    ? `Độ tin cậy: ${selected.confidence}%`
                    : "Chưa nhận dạng OCR"}
                </span>
                <span>{filesById[selected.id] ? "Tệp nhập trong phiên" : "Tài liệu từ báo cáo máy chủ"}</span>
              </div>
              <div className="edit-grid">
                {(
                  [
                    { key: "type", label: "Loại văn bản" },
                    { key: "number", label: "Số / Ký hiệu" },
                    { key: "issuer", label: "Cơ quan ban hành" },
                    { key: "date", label: "Ngày ban hành (dd/mm/yyyy)" },
                    { key: "category", label: "Nhóm phân loại" },
                  ] as const
                ).map((field) => (
                  <label key={field.key}>
                    {field.label}
                    <input
                      value={selected[field.key]}
                      onChange={(e) => setSelected({ ...selected, [field.key]: e.target.value })}
                    />
                  </label>
                ))}
                <label className="full">
                  Tóm tắt
                  <textarea
                    rows={2}
                    value={selected.summary}
                    onChange={(e) => setSelected({ ...selected, summary: e.target.value })}
                  />
                </label>
                <label className="full">
                  Nội dung văn bản
                  <textarea
                    rows={5}
                    value={selected.content}
                    onChange={(e) => setSelected({ ...selected, content: e.target.value })}
                  />
                </label>
              </div>
              <button
                className="secondary-btn"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(selected.content);
                    notify("Đã sao chép nội dung.");
                  } catch {
                    notify(
                      "Không có quyền sao chép. Bạn có thể chọn và sao chép văn bản thủ công.",
                    );
                  }
                }}
              >
                Sao chép nội dung
              </button>
            </div>
            <footer>
              <button className="secondary-btn" onClick={() => downloadDocument(selected)}>
                <Icon name="download" size={16} />
                {filesById[selected.id] ? "Tải tệp gốc" : "Tải nội dung OCR"}
              </button>
              <button className="primary-btn" onClick={confirmDocument}>
                <Icon name="check" size={17} /> Lưu & xác nhận
              </button>
            </footer>
          </div>
        </div>
      )}
      {helpOpen && (
        <div
          className="modal-backdrop"
          onMouseDown={(e) => e.currentTarget === e.target && setHelpOpen(false)}
        >
          <div
            className="detail-modal help-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="help-title"
          >
            <header>
              <div className="modal-file-icon">
                <Icon name="help" />
              </div>
              <div>
                <span>TRUNG TÂM TRỢ GIÚP</span>
                <h2 id="help-title">Làm quen với VĂN BẢN AI</h2>
              </div>
              <button autoFocus aria-label="Đóng hướng dẫn" onClick={() => setHelpOpen(false)}>
                <Icon name="close" />
              </button>
            </header>
            <div className="modal-body">
              <h3>01. Thêm tài liệu</h3>
              <p>
                Chọn tệp hoặc thư mục; khi chọn thư mục, hệ thống quét tất cả tệp trong các thư mục con.
                Tệp có định dạng được hỗ trợ sẽ được nhận dạng và phân loại; định dạng khác được ghi rõ trong danh sách kiểm kê.
              </p>
              <h3>02. Rà soát & phân loại</h3>
              <p>
                Mở tài liệu trong kho, chỉnh sửa thông tin và chọn “Lưu & xác nhận”. Các thống kê và
                nhóm phân loại tự động cập nhật.
              </p>
              <h3>03. Tìm kiếm & xuất dữ liệu</h3>
              <p>
                Tìm theo tên, cơ quan, số hiệu; lọc theo trạng thái và xuất kết quả ra CSV. Dùng
                Ctrl/⌘ K để tìm nhanh.
              </p>
              <h3>04. Thời tiết & góc làm việc</h3>
              <p>
                Chọn thành phố trên thẻ thời tiết để xem dữ liệu từ Open-Meteo; bấm nút cập nhật để
                lấy dự báo mới. Tính năng này cần kết nối Internet. Trong “Góc làm việc”, bạn có thể
                dùng bộ đếm tập trung, thêm và đánh dấu công việc, xem lịch tháng hoặc tải logo SVG.
                Bộ đếm tiếp tục chạy khi chuyển mục; công việc và bộ đếm sẽ đặt lại khi tải lại
                trang.
              </p>
              <div className="demo-note">
                <Icon name="shield" />
                <p>
                  Danh sách tài liệu và nội dung OCR được tải từ báo cáo của máy chủ. Tệp mới được gửi
                  đến dịch vụ OCR nội bộ và tự đồng bộ sau khi xử lý xong.
                </p>
              </div>
            </div>
            <footer>
              <button className="primary-btn" onClick={() => setHelpOpen(false)}>
                Đã hiểu, bắt đầu thôi <Icon name="arrow" size={16} />
              </button>
            </footer>
          </div>
        </div>
      )}
      {toast && (
        <div className="toast" role="status">
          <span>
            <Icon name="check" size={17} />
          </span>
          {toast}
        </div>
      )}
    </div>
  );
}

function DocumentTable({
  documents,
  onSelect,
}: {
  documents: DocumentItem[];
  onSelect: (doc: DocumentItem) => void;
}) {
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            <th>TÀI LIỆU</th>
            <th>LOẠI VĂN BẢN</th>
            <th>CƠ QUAN BAN HÀNH</th>
            <th>SỐ / KÝ HIỆU</th>
            <th>TRẠNG THÁI</th>
            <th>ĐỘ TIN CẬY</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {documents.length ? (
            documents.map((doc) => (
              <tr key={doc.id} onClick={() => onSelect(doc)}>
                <td>
                  <div className="document-cell">
                    <span className={`file-icon ext-${doc.name.split(".").pop()?.toLowerCase()}`}>
                      {doc.name.split(".").pop()?.toUpperCase()}
                    </span>
                    <div>
                      {doc.sourcePath ? <button className="document-original-link" type="button" onClick={async (event) => { event.stopPropagation(); try { await requestJson("/api/open-document", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source: doc.sourcePath }) }); } catch { window.alert("Không thể mở tệp gốc trên máy tính."); } }} title="Mở tệp gốc trên máy tính">{doc.name}</button> : <strong>{doc.name}</strong>}
                      <small>
                        {doc.date} · {doc.pages || "—"} trang
                      </small>
                    </div>
                  </div>
                </td>
                <td>{doc.type}</td>
                <td>{doc.issuer}</td>
                <td>
                  <span className="doc-number">{doc.number}</span>
                </td>
                <td>
                  <span className={`status ${doc.status}`}>
                    <i />
                    {statusText[doc.status]}
                  </span>
                </td>
                <td>
                  <div className="confidence">
                    <span>
                      <i style={{ width: `${doc.confidence}%` }} />
                    </span>
                    <b>{doc.confidence ? `${doc.confidence}%` : "—"}</b>
                  </div>
                </td>
                <td>
                  <button className="row-arrow" aria-label={`Xem ${doc.name}`}>
                    <Icon name="chevron" size={16} />
                  </button>
                </td>
              </tr>
            ))
          ) : (
            <tr>
              <td colSpan={7} className="empty-state">
                <Icon name="search" />
                <strong>Không tìm thấy tài liệu</strong>
                <span>Thử thay đổi từ khóa hoặc bộ lọc.</span>
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

