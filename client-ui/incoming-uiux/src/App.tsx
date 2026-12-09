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

const seedDocuments: DocumentItem[] = [
  {
    id: 1,
    name: "QD_2387_UBND_2026.pdf",
    type: "Quyết định",
    category: "UBND Thành phố / Quyết định",
    issuer: "UBND TP. Hà Nội",
    number: "2387/QĐ-UBND",
    date: "24/11/2026",
    status: "classified",
    confidence: 98.4,
    pages: 6,
    summary: "Phê duyệt kế hoạch chuyển đổi số trong hoạt động hành chính nhà nước.",
    content:
      "ỦY BAN NHÂN DÂN THÀNH PHỐ HÀ NỘI\n\nQUYẾT ĐỊNH\nVề việc phê duyệt kế hoạch chuyển đổi số trong hoạt động hành chính nhà nước năm 2026...",
  },
  {
    id: 2,
    name: "Cong_van_1524_BNV.pdf",
    type: "Công văn",
    category: "Bộ Nội vụ / Công văn",
    issuer: "Bộ Nội vụ",
    number: "1524/BNV-CCHC",
    date: "23/11/2026",
    status: "classified",
    confidence: 97.1,
    pages: 3,
    summary: "Hướng dẫn triển khai công tác cải cách hành chính quý IV.",
    content:
      "BỘ NỘI VỤ\nSố: 1524/BNV-CCHC\nV/v hướng dẫn triển khai công tác cải cách hành chính...",
  },
  {
    id: 3,
    name: "Bao_cao_tong_hop_Q4.docx",
    type: "Báo cáo",
    category: "Văn phòng Chính phủ / Báo cáo",
    issuer: "Văn phòng Chính phủ",
    number: "481/BC-VPCP",
    date: "22/11/2026",
    status: "review",
    confidence: 82.6,
    pages: 18,
    summary: "Báo cáo tổng hợp tình hình thực hiện nhiệm vụ quý IV năm 2026.",
    content: "BÁO CÁO TỔNG HỢP\nTình hình thực hiện nhiệm vụ quý IV năm 2026...",
  },
  {
    id: 4,
    name: "Thong_tu_08_2026_TT-BTC.pdf",
    type: "Thông tư",
    category: "Bộ Tài chính / Thông tư",
    issuer: "Bộ Tài chính",
    number: "08/2026/TT-BTC",
    date: "20/11/2026",
    status: "classified",
    confidence: 99.2,
    pages: 24,
    summary: "Quy định về quản lý và sử dụng ngân sách cho chuyển đổi số.",
    content: "BỘ TÀI CHÍNH\nTHÔNG TƯ\nQuy định về quản lý và sử dụng ngân sách...",
  },
  {
    id: 5,
    name: "Ke_hoach_73_KH-UBND_scan.jpg",
    type: "Kế hoạch",
    category: "UBND Thành phố / Kế hoạch",
    issuer: "UBND TP. Đà Nẵng",
    number: "73/KH-UBND",
    date: "19/11/2026",
    status: "classified",
    confidence: 94.8,
    pages: 2,
    summary: "Kế hoạch tổ chức hội nghị sơ kết công tác năm.",
    content: "KẾ HOẠCH\nTổ chức hội nghị sơ kết công tác năm 2026...",
  },
  {
    id: 6,
    name: "Scan_20261118_0942.png",
    type: "Chưa xác định",
    category: "Tài liệu cần rà soát",
    issuer: "Chưa xác định",
    number: "—",
    date: "18/11/2026",
    status: "error",
    confidence: 41.3,
    pages: 1,
    summary: "Ảnh có độ tương phản thấp, cần quét lại hoặc nhập thông tin thủ công.",
    content: "Nội dung OCR không đủ độ tin cậy để hiển thị.",
  },
  {
    id: 7,
    name: "Nghi_quyet_42_NQ-HDND.pdf",
    type: "Nghị quyết",
    category: "HĐND Tỉnh / Nghị quyết",
    issuer: "HĐND tỉnh Quảng Ninh",
    number: "42/NQ-HĐND",
    date: "17/11/2026",
    status: "classified",
    confidence: 98.7,
    pages: 9,
    summary: "Nghị quyết về kế hoạch phát triển kinh tế - xã hội.",
    content: "HỘI ĐỒNG NHÂN DÂN TỈNH QUẢNG NINH\nNGHỊ QUYẾT...",
  },
  {
    id: 8,
    name: "Giay_moi_hop_lien_nganh.pdf",
    type: "Giấy mời",
    category: "Sở Tư pháp / Giấy mời",
    issuer: "Sở Tư pháp",
    number: "214/GM-STP",
    date: "16/11/2026",
    status: "review",
    confidence: 79.5,
    pages: 1,
    summary: "Giấy mời tham dự cuộc họp liên ngành tháng 11.",
    content: "GIẤY MỜI\nTham dự cuộc họp liên ngành...",
  },
];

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
  const [documents, setDocuments] = useState<DocumentItem[]>(seedDocuments);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const [category, setCategory] = useState("");
  const [selected, setSelected] = useState<DocumentItem | null>(null);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [progress, setProgress] = useState(0);
  const [toast, setToast] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [settingsSaved, setSettingsSaved] = useState(true);
  const [dark, setDark] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [notificationsRead, setNotificationsRead] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [filesById, setFilesById] = useState<Record<number, File>>({});
  const [activity, setActivity] = useState([
    "Có 2 tài liệu cần rà soát thông tin.",
    "1 tài liệu mẫu có chất lượng nhận dạng thấp.",
  ]);
  const fileRef = useRef<HTMLInputElement>(null);
  const folderRef = useRef<HTMLInputElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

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
          (!category || doc.category === category)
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

  async function processFiles(list: FileList | File[]) {
    if (processing) return;
    const files = Array.from(list).filter(
      (file) =>
        /\.(pdf|docx?|xlsx?|png|jpe?g|txt)$/i.test(file.name) && file.size <= 100 * 1024 * 1024,
    );
    const skipped = list.length - files.length;
    if (!files.length) {
      notify("Vui lòng chọn tệp hỗ trợ, không quá 100MB/tệp.");
      return;
    }
    setProcessing(true);
    setProgress(0);
    try {
      const added: DocumentItem[] = [];
      const originals: Record<number, File> = {};
      for (const [index, file] of files.entries()) {
        const id = Date.now() + index;
        const text = file.name.toLowerCase().endsWith(".txt") ? await file.text() : "";
        originals[id] = file;
        added.push({
          id,
          name: file.name,
          type: "Chưa xác định",
          category: "Tài liệu mới tiếp nhận",
          issuer: "Chưa xác định",
          number: "—",
          date: new Intl.DateTimeFormat("vi-VN").format(new Date()),
          status: "review",
          confidence: 0,
          pages: 0,
          summary:
            "Tài liệu nhập trong phiên này. Vui lòng bổ sung thông tin và xác nhận thủ công.",
          content:
            text ||
            "Chưa trích xuất nội dung. Bản trải nghiệm chưa kết nối dịch vụ OCR; bạn có thể tải tệp gốc hoặc nhập nội dung thủ công.",
        });
        setProgress(Math.round(((index + 1) / files.length) * 100));
      }
      setDocuments((current) => [...added, ...current]);
      setFilesById((current) => ({ ...current, ...originals }));
      setActivity((current) => [
        `Đã nhập ${files.length} tài liệu mới, đang chờ rà soát.`,
        ...current,
      ]);
      setNotificationsRead(false);
      notify(
        `Đã nhập ${files.length} tài liệu${skipped ? `; bỏ qua ${skipped} tệp không hợp lệ` : ""}. Dữ liệu chỉ giữ trong phiên này.`,
      );
    } catch {
      notify("Không thể đọc tệp. Vui lòng thử lại.");
    } finally {
      setProcessing(false);
      if (fileRef.current) fileRef.current.value = "";
      if (folderRef.current) folderRef.current.value = "";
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
        accept=".pdf,.doc,.docx,.xls,.xlsx,.png,.jpg,.jpeg,.txt"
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
            <span className="live-dot" />
            <div>
              <strong>Không gian trải nghiệm</strong>
              <small>Dữ liệu trong phiên làm việc</small>
            </div>
          </div>
          <div className="engine-meter">
            <span />
          </div>
          <div className="engine-foot">
            <span>OCR chưa kết nối</span>
            <span>DEMO</span>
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
                    <p>PDF, Word, Excel, TXT hoặc hình ảnh · Tối đa 100MB/tệp</p>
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
                    {groups.slice(0, 2).map((group, index) => (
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
                          <small>{group.name.split(" / ")[1] || "Hồ sơ hành chính"}</small>
                        </span>
                        <b>{group.count}</b>
                        <Icon name="chevron" size={14} />
                      </button>
                    ))}
                  </div>
                </section>
              </div>

              {processing && (
                <section className="processing-card">
                  <div className="processing-icon">
                    <Icon name="spark" />
                  </div>
                  <div>
                    <strong>Đang nhập tài liệu</strong>
                    <span>Đọc tệp và thêm vào không gian làm việc…</span>
                  </div>
                  <b>{progress}%</b>
                  <div className="progress">
                    <i style={{ width: `${progress}%` }} />
                  </div>
                </section>
              )}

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
                {groups.map((group, index) => {
                  const percentage = Math.max(
                    8,
                    Math.round((group.count / documents.length) * 100),
                  );
                  return (
                    <button
                      className="group-card"
                      key={group.name}
                      onClick={() => {
                        openDocuments("all", group.name);
                      }}
                    >
                      <div className={`group-icon g${index % 4}`}>
                        <Icon name={index % 2 ? "layers" : "file"} />
                      </div>
                      <span className="group-arrow">
                        <Icon name="arrow" size={18} />
                      </span>
                      <h3>{group.name.split(" / ")[0]}</h3>
                      <p>{group.name.split(" / ")[1] || "Tài liệu hành chính"}</p>
                      <div className="group-bar">
                        <i style={{ width: `${percentage}%` }} />
                      </div>
                      <footer>
                        <span>
                          <strong>{group.count}</strong> tài liệu
                        </span>
                        <span>{group.review ? `${group.review} cần rà soát` : "Đã hoàn tất"}</span>
                      </footer>
                    </button>
                  );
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
                      <dd>Chưa kết nối</dd>
                    </div>
                    <div>
                      <dt>Phiên bản máy khách</dt>
                      <dd>v2.6.0 Stable</dd>
                    </div>
                    <div>
                      <dt>Mô hình nhận dạng</dt>
                      <dd>Dữ liệu mẫu minh họa</dd>
                    </div>
                    <div>
                      <dt>Định dạng dữ liệu</dt>
                      <dd>UTF-8 · Lưu trong phiên</dd>
                    </div>
                  </dl>
                  <footer>
                    <span>OCR/AI cần dịch vụ kết nối riêng.</span>
                    <button className="secondary-btn" onClick={() => setHelpOpen(true)}>
                      <Icon name="help" size={17} /> Tìm hiểu thêm
                    </button>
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
                    ? `Độ tin cậy mẫu: ${selected.confidence}%`
                    : "Chưa nhận dạng OCR"}
                </span>
                <span>{filesById[selected.id] ? "Tệp nhập trong phiên" : "Dữ liệu minh họa"}</span>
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
                {filesById[selected.id] ? "Tải tệp gốc" : "Tải nội dung mẫu"}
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
                Chọn tệp, thư mục hoặc kéo thả PDF, Word, Excel, TXT và hình ảnh (tối đa 100MB/tệp).
                Tệp TXT có thể đọc nội dung trực tiếp.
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
                  Đây là bản trải nghiệm với 8 tài liệu mẫu. Dữ liệu nhập và thay đổi chỉ giữ trong
                  phiên, mất khi tải lại trang. OCR/AI, tài khoản và lưu trữ máy chủ chưa được kết
                  nối.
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
                      <strong>{doc.name}</strong>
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
