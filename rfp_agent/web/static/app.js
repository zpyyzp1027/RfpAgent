/**
 * RFP Auto-Response Agent — Frontend Logic
 */

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------
let selectedFile = null;
let chatHistory = [];   // [{role, content}]
let isStreaming = false;

// DOM refs
const chatMessages = document.getElementById("chatMessages");
const messageInput = document.getElementById("messageInput");
const btnSend = document.getElementById("btnSend");
const fileInput = document.getElementById("fileInput");
const filePreview = document.getElementById("filePreview");
const fileName = document.getElementById("fileName");
const btnRemoveFile = document.getElementById("btnRemoveFile");
const modelSelect = document.getElementById("modelSelect");
const templateSelect = document.getElementById("templateSelect");
const useLlmCheckbox = document.getElementById("useLlm");
const btnKbStats = document.getElementById("btnKbStats");
const kbModal = document.getElementById("kbModal");
const kbModalBody = document.getElementById("kbModalBody");
const btnCloseModal = document.getElementById("btnCloseModal");
const dropOverlay = document.getElementById("dropOverlay");

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------
async function init() {
    // Load models
    try {
        const resp = await fetch("/api/models");
        const data = await resp.json();
        modelSelect.innerHTML = "";
        for (const [key, label] of Object.entries(data.models)) {
            const opt = document.createElement("option");
            opt.value = key;
            opt.textContent = label;
            if (key === data.default) opt.selected = true;
            modelSelect.appendChild(opt);
        }
    } catch (e) {
        console.error("Failed to load models:", e);
    }

    // Load templates
    try {
        const resp = await fetch("/api/templates");
        const data = await resp.json();
        templateSelect.innerHTML = '<option value="">自动检测模板</option>';
        for (const tpl of data.templates) {
            const opt = document.createElement("option");
            opt.value = tpl;
            opt.textContent = tpl;
            templateSelect.appendChild(opt);
        }
    } catch (e) {
        console.error("Failed to load templates:", e);
    }

    // Auto-resize textarea
    messageInput.addEventListener("input", () => {
        messageInput.style.height = "auto";
        messageInput.style.height = Math.min(messageInput.scrollHeight, 120) + "px";
    });
}

init();

// ---------------------------------------------------------------------------
// Event handlers
// ---------------------------------------------------------------------------

// Send message
btnSend.addEventListener("click", handleSend);
messageInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        handleSend();
    }
});

// File upload
fileInput.addEventListener("change", (e) => {
    if (e.target.files.length > 0) {
        selectFile(e.target.files[0]);
    }
});

btnRemoveFile.addEventListener("click", () => {
    selectedFile = null;
    filePreview.style.display = "none";
    fileInput.value = "";
});

// KB stats
btnKbStats.addEventListener("click", showKbStats);
btnCloseModal.addEventListener("click", () => { kbModal.style.display = "none"; });
kbModal.addEventListener("click", (e) => {
    if (e.target === kbModal) kbModal.style.display = "none";
});

// Drag & drop
document.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropOverlay.style.display = "flex";
});
dropOverlay.addEventListener("dragleave", () => {
    dropOverlay.style.display = "none";
});
dropOverlay.addEventListener("drop", (e) => {
    e.preventDefault();
    dropOverlay.style.display = "none";
    if (e.dataTransfer.files.length > 0) {
        selectFile(e.dataTransfer.files[0]);
    }
});

// ---------------------------------------------------------------------------
// File handling
// ---------------------------------------------------------------------------
function selectFile(file) {
    if (!file.name.match(/\.(xlsx|xls|xlsm)$/i)) {
        addBotMessage("请上传 Excel 文件（.xlsx / .xls / .xlsm）");
        return;
    }
    selectedFile = file;
    fileName.textContent = "📄 " + file.name;
    filePreview.style.display = "flex";
}

// ---------------------------------------------------------------------------
// Send logic
// ---------------------------------------------------------------------------
async function handleSend() {
    if (isStreaming) return;

    const text = messageInput.value.trim();
    const file = selectedFile;

    if (!text && !file) return;

    // Clear input
    messageInput.value = "";
    messageInput.style.height = "auto";

    if (file) {
        // File upload -> RFP answer
        selectedFile = null;
        filePreview.style.display = "none";
        fileInput.value = "";

        addUserMessage(text || `上传了 ${file.name}`);
        await handleFileUpload(file, text);
    } else {
        // Text message -> chat
        addUserMessage(text);
        await handleChatMessage(text);
    }
}

// ---------------------------------------------------------------------------
// RFP Answer flow
// ---------------------------------------------------------------------------
async function handleFileUpload(file, userText) {
    const template = templateSelect.value;
    const useLlm = useLlmCheckbox.checked;
    const model = modelSelect.value;

    if (!template) {
        // Try to auto-detect from filename
        const detected = guessTemplate(file.name);
        if (detected) {
            templateSelect.value = detected;
        } else {
            addBotMessage("请选择运营商模板后重新上传文件。");
            return;
        }
    }

    const tpl = templateSelect.value;

    // Show progress
    const progressId = addProgressCard(file.name);

    // Upload
    const formData = new FormData();
    formData.append("file", file);
    formData.append("template", tpl);
    formData.append("model_key", model);
    formData.append("use_llm", useLlm);

    try {
        updateProgress(progressId, "parsing", "正在上传并解析...");

        const resp = await fetch("/api/answer", { method: "POST", body: formData });
        if (!resp.ok) {
            const err = await resp.json();
            updateProgress(progressId, "error", `上传失败: ${err.detail || resp.statusText}`);
            return;
        }
        const { task_id } = await resp.json();

        // Poll for status
        await pollTaskStatus(task_id, progressId);

    } catch (e) {
        updateProgress(progressId, "error", `错误: ${e.message}`);
    }
}

async function pollTaskStatus(taskId, progressId) {
    const statusMap = {
        pending: "pending",
        parsing: "parsing",
        matching: "matching",
        deep_search: "matching",
        llm_inference: "llm",
        writing: "writing",
        completed: "done",
        failed: "error",
    };
    let logOffset = 0;

    while (true) {
        await sleep(800);
        try {
            const resp = await fetch(`/api/answer/${taskId}/status?log_offset=${logOffset}`);
            const task = await resp.json();

            const phase = statusMap[task.status] || "pending";
            updateProgress(progressId, phase, task.progress_msg);

            // Append new log entries
            if (task.logs && task.logs.length > 0) {
                appendLogEntries(progressId, task.logs);
                logOffset = task.log_total;
            }

            if (task.status === "completed") {
                showDownloadButtons(progressId, taskId, task);
                return;
            }
            if (task.status === "failed") {
                updateProgress(progressId, "error", task.error || "未知错误");
                return;
            }
        } catch (e) {
            updateProgress(progressId, "error", `轮询失败: ${e.message}`);
            return;
        }
    }
}

// ---------------------------------------------------------------------------
// Chat flow
// ---------------------------------------------------------------------------
async function handleChatMessage(text) {
    isStreaming = true;
    btnSend.disabled = true;

    const msgEl = addBotMessage("", true);  // streaming=true
    const contentEl = msgEl.querySelector(".message-content");

    try {
        const resp = await fetch("/api/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                message: text,
                history: chatHistory.slice(-10),  // last 10 messages
                model: modelSelect.value,
                stream: true,
            }),
        });

        if (!resp.ok) {
            const err = await resp.json();
            contentEl.textContent = `错误: ${err.detail || resp.statusText}`;
            return;
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let fullText = "";

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            const chunk = decoder.decode(value, { stream: true });
            const lines = chunk.split("\n");

            for (const line of lines) {
                if (!line.startsWith("data: ")) continue;
                const data = line.slice(6);

                if (data === "[DONE]") continue;
                if (data.startsWith("[ERROR]")) {
                    fullText += `\n\n_${data}_`;
                    contentEl.innerHTML = renderMarkdown(fullText);
                    continue;
                }

                // Unescape newlines from SSE
                const text = data.replace(/\\n/g, "\n");
                fullText += text;
                contentEl.innerHTML = renderMarkdown(fullText);
                scrollToBottom();
            }
        }

        // Update history
        chatHistory.push({ role: "user", content: text });
        chatHistory.push({ role: "assistant", content: fullText });

    } catch (e) {
        contentEl.textContent = `请求失败: ${e.message}`;
    } finally {
        isStreaming = false;
        btnSend.disabled = false;
    }
}

// ---------------------------------------------------------------------------
// UI helpers
// ---------------------------------------------------------------------------
function addUserMessage(text) {
    const div = document.createElement("div");
    div.className = "message user";
    div.innerHTML = `
        <div class="message-avatar">👤</div>
        <div class="message-content">${escapeHtml(text)}</div>
    `;
    chatMessages.appendChild(div);
    scrollToBottom();
}

function addBotMessage(text, streaming = false) {
    const div = document.createElement("div");
    div.className = "message bot";
    div.innerHTML = `
        <div class="message-avatar">🤖</div>
        <div class="message-content">${streaming ? '<span class="spinner"></span>' : renderMarkdown(text)}</div>
    `;
    chatMessages.appendChild(div);
    scrollToBottom();
    return div;
}

function addProgressCard(filename) {
    const id = "prog-" + Date.now();
    const div = document.createElement("div");
    div.className = "message bot";
    div.innerHTML = `
        <div class="message-avatar">🤖</div>
        <div class="message-content">
            <p>正在处理 <strong>${escapeHtml(filename)}</strong></p>
            <div class="progress-card" id="${id}">
                <div class="progress-step active" data-step="parsing">
                    <span class="icon"><span class="spinner"></span></span>
                    <span>解析标书...</span>
                </div>
                <div class="progress-step" data-step="matching">
                    <span class="icon">⏳</span>
                    <span>匹配知识库</span>
                </div>
                <div class="progress-step" data-step="llm">
                    <span class="icon">⏳</span>
                    <span>LLM 推理</span>
                </div>
                <div class="progress-step" data-step="writing">
                    <span class="icon">⏳</span>
                    <span>生成输出</span>
                </div>
                <button class="log-toggle" data-expanded="true" onclick="toggleLogPanel('${id}')">📋 处理日志 ▾</button>
                <div class="log-panel" id="${id}-logs"></div>
            </div>
        </div>
    `;
    chatMessages.appendChild(div);
    scrollToBottom();
    return id;
}

function toggleLogPanel(progressId) {
    const panel = document.getElementById(progressId + "-logs");
    const btn = document.querySelector(`#${progressId} .log-toggle`);
    if (!panel || !btn) return;
    const expanded = btn.getAttribute("data-expanded") === "true";
    if (expanded) {
        panel.style.display = "none";
        btn.setAttribute("data-expanded", "false");
        btn.textContent = "📋 处理日志 ▸";
    } else {
        panel.style.display = "block";
        btn.setAttribute("data-expanded", "true");
        btn.textContent = "📋 处理日志 ▾";
        panel.scrollTop = panel.scrollHeight;
    }
}

function appendLogEntries(progressId, logEntries) {
    const panel = document.getElementById(progressId + "-logs");
    if (!panel || !logEntries || logEntries.length === 0) return;
    for (const entry of logEntries) {
        const line = document.createElement("div");
        line.className = "log-line";
        const d = new Date(entry.ts * 1000);
        const ts = d.toLocaleTimeString("zh-CN", { hour12: false });
        line.innerHTML =
            `<span class="log-ts">${ts}</span>` +
            `<span class="log-level-${entry.level}">[${entry.level}]</span> ` +
            `<span class="log-msg">${escapeHtml(entry.msg)}</span>`;
        panel.appendChild(line);
    }
    // Auto-scroll if user hasn't scrolled up
    if (panel.scrollHeight - panel.scrollTop - panel.clientHeight < 60) {
        panel.scrollTop = panel.scrollHeight;
    }
    scrollToBottom();
}

function updateProgress(progressId, activeStep, message) {
    const card = document.getElementById(progressId);
    if (!card) return;

    const steps = card.querySelectorAll(".progress-step");
    const stepOrder = ["parsing", "matching", "llm", "writing", "done"];
    const activeIdx = stepOrder.indexOf(activeStep);

    steps.forEach((step) => {
        const stepName = step.getAttribute("data-step");
        const idx = stepOrder.indexOf(stepName);

        step.classList.remove("active", "done", "error");

        if (activeStep === "error") {
            if (stepName === activeStep || step.classList.contains("active")) {
                step.classList.add("error");
                step.querySelector(".icon").textContent = "❌";
                step.querySelector("span:last-child").textContent = message;
            }
        } else if (idx < activeIdx) {
            step.classList.add("done");
            step.querySelector(".icon").textContent = "✅";
        } else if (idx === activeIdx) {
            step.classList.add("active");
            step.querySelector(".icon").innerHTML = '<span class="spinner"></span>';
            step.querySelector("span:last-child").textContent = message || step.querySelector("span:last-child").textContent;
        }
    });

    if (activeStep === "error") {
        // Mark current active as error
        const activeEl = card.querySelector(".progress-step.active");
        if (activeEl) {
            activeEl.classList.remove("active");
            activeEl.classList.add("error");
            activeEl.querySelector(".icon").textContent = "❌";
            activeEl.querySelector("span:last-child").textContent = message;
        }
    }

    scrollToBottom();
}

function showDownloadButtons(progressId, taskId, task) {
    const card = document.getElementById(progressId);
    if (!card) return;

    // Mark all steps done
    card.querySelectorAll(".progress-step").forEach((step) => {
        step.classList.remove("active");
        step.classList.add("done");
        step.querySelector(".icon").textContent = "✅";
    });

    // Update last step text
    const lastStep = card.querySelector('[data-step="writing"]');
    if (lastStep) {
        lastStep.querySelector("span:last-child").textContent = task.progress_msg;
    }

    // Add download buttons
    const btns = document.createElement("div");
    btns.className = "download-buttons";

    if (task.output_answered) {
        btns.innerHTML += `<a class="btn-download" href="/api/answer/${taskId}/download/answered" target="_blank">📥 应答结果</a>`;
    }
    if (task.output_diff) {
        btns.innerHTML += `<a class="btn-download" href="/api/answer/${taskId}/download/diff" target="_blank">📊 差异报告</a>`;
    }
    if (task.output_report) {
        btns.innerHTML += `<a class="btn-download" href="/api/answer/${taskId}/download/report" target="_blank">📄 文本报告</a>`;
    }

    card.appendChild(btns);
    scrollToBottom();
}

// ---------------------------------------------------------------------------
// KB Stats Modal
// ---------------------------------------------------------------------------
async function showKbStats() {
    kbModal.style.display = "flex";
    kbModalBody.innerHTML = "加载中...";

    try {
        const resp = await fetch("/api/kb/stats");
        const stats = await resp.json();

        let html = `<p><strong>总计:</strong> ${stats.total_cases} 条 case</p>`;

        html += "<table><tr><th>运营商</th><th>数量</th></tr>";
        for (const [op, cnt] of Object.entries(stats.by_operator || {})) {
            html += `<tr><td>${op}</td><td>${cnt}</td></tr>`;
        }
        html += "</table>";

        html += "<table><tr><th>区域</th><th>数量</th></tr>";
        for (const [reg, cnt] of Object.entries(stats.by_region || {})) {
            html += `<tr><td>${reg}</td><td>${cnt}</td></tr>`;
        }
        html += "</table>";

        kbModalBody.innerHTML = html;
    } catch (e) {
        kbModalBody.innerHTML = `<p style="color:var(--red)">加载失败: ${e.message}</p>`;
    }
}

// ---------------------------------------------------------------------------
// Template auto-detection
// ---------------------------------------------------------------------------
function guessTemplate(filename) {
    const lower = filename.toLowerCase();
    const mapping = {
        verizon: "verizon_fwa",
        vzw: "verizon_fwa",
        "compliance_matrix": "att",
        att: "att",
        ee: "ee",
        softbank: "softbank",
        tmo: "tmo",
        "t-mobile": "tmo",
        gcf: "gcf",
        ptcrb: "ptcrb",
    };
    for (const [kw, tpl] of Object.entries(mapping)) {
        if (lower.includes(kw)) return tpl;
    }
    return "";
}

// ---------------------------------------------------------------------------
// Utilities
// ---------------------------------------------------------------------------
function scrollToBottom() {
    const container = document.querySelector(".chat-container");
    container.scrollTop = container.scrollHeight;
}

function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
}

function renderMarkdown(text) {
    if (!text) return "";
    // Simple markdown rendering
    let html = escapeHtml(text);
    // Bold
    html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    // Inline code
    html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
    // Links
    html = html.replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2" target="_blank">$1</a>');
    // Lists
    html = html.replace(/^- (.+)$/gm, "<li>$1</li>");
    html = html.replace(/(<li>.*<\/li>)/s, "<ul>$1</ul>");
    // Newlines
    html = html.replace(/\n/g, "<br>");
    return html;
}
