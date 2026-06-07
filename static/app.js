// Configure marked with highlight.js
marked.setOptions({
  highlight: function(code, lang) {
    if (lang && hljs.getLanguage(lang)) {
      try { return hljs.highlight(code, { language: lang }).value; }
      catch (e) { /* fall through */ }
    }
    try { return hljs.highlightAuto(code).value; }
    catch (e) { return code; }
  },
  breaks: true,
});

function chatApp() {
  return {
    sessions: [],
    currentSession: "default",
    messages: [],
    models: [],
    currentModel: "",
    configSource: "auto",
    presets: [],
    activePreset: "Default",
    inputText: "",
    attachedImages: [],  // {dataUrl, name}
    streaming: false,
    _scrollPending: false,
    showSettings: true,
    baseUrl: "",
    apiKeyMasked: "",
    sidebarWidth: 220,
    settingsWidth: 250,

    async init() {
      // Phase 1: config + sessions + presets (independent)
      await Promise.all([this.loadConfig(), this.loadSessions(), this.loadPresets()]);
      // Phase 2: models + messages (depend on session name from phase 1)
      await Promise.all([this.loadModels(), this.loadMessages()]);
    },

    async loadConfig() {
      try {
        const r = await fetch("/api/config");
        const d = await r.json();
        this.baseUrl = d.base_url;
        this.apiKeyMasked = d.api_key;
      } catch (e) { /* offline */ }
    },

    async loadSessions() {
      try {
        const r = await fetch("/api/sessions");
        const tree = await r.json();
        // Flatten for active check
        const flat = [];
        const walk = (nodes, depth) => {
          for (const n of nodes) {
            n._depth = depth;
            n._collapsed = false;
            flat.push(n);
            if (n.children) walk(n.children, depth + 1);
          }
        };
        walk(tree, 0);
        this.sessions = tree;
        if (!flat.find(s => s.name === this.currentSession && s.type === "session")) {
          const first = flat.find(s => s.type === "session");
          this.currentSession = first?.name || "default";
        }
      } catch (e) { /* offline */ }
    },

    async loadModels() {
      try {
        const r = await fetch("/api/models");
        const d = await r.json();
        this.models = d.models || [];
        this.currentModel = d.current || (this.models[0] || "");
      } catch (e) { /* offline */ }
    },

    async loadMessages() {
      try {
        const r = await fetch(`/api/sessions/${encodeURIComponent(this.currentSession)}/messages`);
        if (r.ok) {
          const msgs = await r.json();
          this.messages = msgs.map(m => ({
            ...m,
            time: m.time || "",
            streaming: false,
          }));
        }
      } catch (e) { this.messages = []; }
      this.scrollToBottom();
    },

    async switchSession(name) {
      this.currentSession = name;
      await this.loadMessages();
      await this.loadSessions();
    },

    flattenSessions() {
      const flat = [];
      const walk = (nodes, parentCollapsed) => {
        for (const n of nodes) {
          flat.push(n);
          if (n.children && !n._collapsed) walk(n.children, n._collapsed || parentCollapsed);
        }
      };
      walk(this.sessions, false);
      return flat;
    },

    isCollapsed(node) {
      // Check if any ancestor topic is collapsed
      const findAncestor = (nodes, target, path) => {
        for (const n of nodes) {
          if (n.name === target.name && n.type === target.type) return path;
          if (n.children) {
            const found = findAncestor(n.children, target, [...path, n]);
            if (found) return found;
          }
        }
        return null;
      };
      const ancestors = findAncestor(this.sessions, node, []);
      if (!ancestors) return false;
      return ancestors.some(a => a._collapsed);
    },

    async newSession() {
      const name = prompt("会话名称（留空自动生成，支持 工作/项目名 分组）：");
      try {
        const r = await fetch("/api/sessions", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: name || "" }),
        });
        const d = await r.json();
        this.currentSession = d.name;
        this.messages = [];
        await this.loadSessions();
      } catch (e) {}
    },

    async deleteSession(name) {
      if (!confirm(`删除会话 "${name}"？`)) return;
      try {
        await fetch(`/api/sessions/${encodeURIComponent(name)}`, { method: "DELETE" });
      } catch (e) {}
      await this.loadSessions();
      if (this.currentSession === name) {
        this.currentSession = this.sessions[0]?.name || "default";
        await this.loadMessages();
      }
    },

    async clearSession() {
      if (!confirm("清空当前会话？")) return;
      this.messages = [];
    },

    exportSession(format) {
      const url = `/api/export/${encodeURIComponent(this.currentSession)}?format=${format}`;
      const a = document.createElement("a");
      a.href = url;
      a.download = "";
      a.click();
    },

    handleImagePaste(e) {
      const items = e.clipboardData?.items;
      if (!items) return;
      for (const item of items) {
        if (item.type.startsWith("image/")) {
          e.preventDefault();
          const file = item.getAsFile();
          this.addImageFile(file);
        }
      }
    },

    handleImageDrop(e) {
      e.preventDefault();
      const files = e.dataTransfer?.files;
      if (!files) return;
      for (const file of files) {
        if (file.type.startsWith("image/")) {
          this.addImageFile(file);
        }
      }
    },

    handleImageSelect(e) {
      const files = e.target.files;
      if (!files) return;
      for (const file of files) {
        this.addImageFile(file);
      }
      e.target.value = "";
    },

    addImageFile(file) {
      if (this.attachedImages.length >= 5) return;
      const reader = new FileReader();
      reader.onload = (ev) => {
        this.attachedImages.push({ dataUrl: ev.target.result, name: file.name });
      };
      reader.readAsDataURL(file);
    },

    removeImage(idx) {
      this.attachedImages.splice(idx, 1);
    },

    async switchModel(model) {
      try {
        await fetch("/api/model", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ model }),
        });
      } catch (e) {}
      this.currentModel = model;
    },

    async refreshModels() {
      await this.loadModels();
    },

    async loadPresets() {
      try {
        const r = await fetch("/api/presets");
        const d = await r.json();
        this.presets = d.presets || [];
        this.activePreset = d.active || "Default";
      } catch (e) { /* offline */ }
    },

    async switchPreset(name) {
      try {
        await fetch("/api/preset", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name }),
        });
      } catch (e) {}
      this.activePreset = name;
    },

    async newPreset() {
      const name = prompt("预设名称：");
      if (!name || !name.trim()) return;
      const prompt_text = prompt("System Prompt（描述 AI 的行为）：");
      if (prompt_text === null) return;
      try {
        const r = await fetch("/api/presets", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: name.trim(), system_prompt: prompt_text }),
        });
        if (!r.ok) {
          const d = await r.json();
          alert(d.error || "创建失败");
          return;
        }
      } catch (e) { alert("创建失败: " + e.message); }
      await this.loadPresets();
      this.activePreset = name.trim();
    },

    async switchSource(source) {
      try {
        const r = await fetch("/api/config/source", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ source }),
        });
        const d = await r.json();
        this.baseUrl = d.base_url;
        this.apiKeyMasked = d.api_key;
        this.currentModel = d.model || this.currentModel;
      } catch (e) {}
      this.configSource = source;
      await this.loadModels();
    },

    async sendMessage() {
      const text = this.inputText.trim();
      const hasImages = this.attachedImages.length > 0;
      if ((!text && !hasImages) || this.streaming) return;
      this.inputText = "";
      const images = this.attachedImages.map(i => i.dataUrl);
      this.attachedImages = [];

      const now = new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
      const displayContent = text + (hasImages ? " [图片]" : "");
      this.messages.push({ role: "user", content: displayContent, time: now, streaming: false, hasImages });
      this.streaming = true;
      this.scrollToBottom();

      const aiIdx = this.messages.length;
      this.messages.push({ role: "assistant", content: "", time: "", streaming: true });

      try {
        const body = {
          session: this.currentSession,
          model: this.currentModel,
          message: text,
        };
        if (images.length > 0) body.images = images;
        const resp = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let fullContent = "";
        let buffer = "";

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop(); // keep incomplete line

          for (const line of lines) {
            if (line.startsWith("data: ")) {
              try {
                const data = JSON.parse(line.slice(6));
                if (data.type === "token") {
                  fullContent += data.text;
                  this.messages[aiIdx].content = fullContent;
                  this.scrollToBottom();
                } else if (data.type === "done") {
                  this.messages[aiIdx].time = new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
                  this.messages[aiIdx].streaming = false;
                } else if (data.type === "error") {
                  this.messages[aiIdx].content = "错误: " + data.message;
                  this.messages[aiIdx].streaming = false;
                }
              } catch (e) { /* partial JSON */ }
            }
          }
        }
      } catch (e) {
        this.messages[aiIdx].content = "连接错误: " + e.message;
        this.messages[aiIdx].streaming = false;
      }
      this.streaming = false;
      await this.loadSessions(); // refresh message counts
    },

    editMessage(idx) {
      const msg = this.messages[idx];
      if (msg.role !== "user") return;
      const newContent = prompt("编辑消息：", msg.content);
      if (newContent === null || newContent.trim() === "") return;
      // Truncate messages from this point and trigger re-send
      this.messages = this.messages.slice(0, idx);
      this.inputText = newContent.trim();
      // Also truncate server-side
      fetch("/api/chat/edit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session: this.currentSession,
          index: idx,
          content: newContent.trim(),
        }),
      }).then(() => this.sendMessage());
    },

    renderMarkdown(text) {
      if (!text) return "";
      try {
        let html = marked.parse(text);
        // Render KaTeX math: $$...$$ and $...$
        html = html.replace(/\$\$([\s\S]*?)\$\$/g, (_, math) => {
          try { return katex.renderToString(math.trim(), { displayMode: true, throwOnError: false }); }
          catch (e) { return `<code>${math}</code>`; }
        });
        html = html.replace(/\$(.*?)\$/g, (_, math) => {
          try { return katex.renderToString(math.trim(), { displayMode: false, throwOnError: false }); }
          catch (e) { return `<code>${math}</code>`; }
        });
        return html;
      } catch (e) {
        return text.replace(/</g, "&lt;").replace(/>/g, "&gt;");
      }
    },

    scrollToBottom() {
      if (this._scrollPending) return;
      this._scrollPending = true;
      requestAnimationFrame(() => {
        this._scrollPending = false;
        const el = this.$refs.msgContainer;
        if (el) el.scrollTop = el.scrollHeight;
      });
    },

    // Drag resize
    startSidebarResize(e) {
      const startX = e.clientX;
      const startW = this.sidebarWidth;
      const onMove = (ev) => {
        this.sidebarWidth = Math.max(160, startW + ev.clientX - startX);
      };
      const onUp = () => {
        document.removeEventListener("mousemove", onMove);
        document.removeEventListener("mouseup", onUp);
      };
      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp);
    },

    startSettingsResize(e) {
      const startX = e.clientX;
      const startW = this.settingsWidth;
      const onMove = (ev) => {
        this.settingsWidth = Math.max(180, startW - (ev.clientX - startX));
      };
      const onUp = () => {
        document.removeEventListener("mousemove", onMove);
        document.removeEventListener("mouseup", onUp);
      };
      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp);
    },
  };
}
