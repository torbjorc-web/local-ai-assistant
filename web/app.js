const loginScreen = document.getElementById("login-screen");
const loginForm = document.getElementById("login-form");
const loginStatus = document.getElementById("login-status");
const loginUsername = document.getElementById("login-username");
const loginPassword = document.getElementById("login-password");
const app = document.getElementById("app");
const logoutButton = document.getElementById("logout-button");
const originalFetch = window.fetch.bind(window);

function showLogin(message) {
    app.hidden = true;
    loginScreen.hidden = false;
    loginForm.hidden = false;
    loginPassword.value = "";
    loginStatus.textContent = message;
}

window.fetch = async (...args) => {
    const response = await originalFetch(...args);
    if (response.status === 401 && !String(args[0]).startsWith("/auth/")) {
        showLogin("Økten er utløpt. Logg inn på nytt.");
    }
    return response;
};

function showApp() {
    loginPassword.value = "";
    loginScreen.hidden = true;
    app.hidden = false;
    updateConversationInfo();
    checkHealth();
    loadConversations();
    loadMemories();
    loadDocuments();
}

loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    loginStatus.textContent = "Logger inn...";
    try {
        const response = await fetch("/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                username: loginUsername.value,
                password: loginPassword.value,
            }),
        });
        if (response.ok) {
            showApp();
        } else if (response.status === 429) {
            showLogin("For mange innloggingsforsøk. Prøv igjen senere.");
        } else if (response.status === 503) {
            showLogin("Innlogging er ikke konfigurert på serveren.");
        } else {
            showLogin("Innlogging mislyktes. Kontroller brukernavn og passord.");
        }
    } catch (error) {
        showLogin("Kunne ikke kontakte serveren.");
    }
});

logoutButton.addEventListener("click", async () => {
    try {
        const response = await fetch("/auth/logout", { method: "POST" });
        if (!response.ok) {
            throw new Error("Logout failed");
        }
        window.location.reload();
    } catch (error) {
        statusElement.textContent = "Kunne ikke logge ut.";
    }
});

const form = document.getElementById(
    "chat-form"
);

const input = document.getElementById(
    "message-input"
);

const messages = document.getElementById(
    "messages"
);

const sendButton = document.getElementById(
    "send-button"
);

const newChatButton = document.getElementById(
    "new-chat-button"
);

const conversationList =
    document.getElementById(
        "conversation-list"
    );

const sidebarNewChatButton =
    document.getElementById(
        "sidebar-new-chat-button"
    );

const memoryList =
    document.getElementById(
        "memory-list"
    );

const memoryForm =
    document.getElementById(
        "memory-form"
    );

const memoryInput =
    document.getElementById(
        "memory-input"
    );

const addMemoryButton =
    document.getElementById(
        "add-memory-button"
    );

const memoryStatus =
    document.getElementById(
        "memory-status"
    );

const documentList =
    document.getElementById(
        "document-list"
    );

const indexDocumentsButton =
    document.getElementById(
        "index-documents-button"
    );

const documentStatus =
    document.getElementById(
        "document-status"
    );

const documentUploadForm =
    document.getElementById(
        "document-upload-form"
    );

const documentFileInput =
    document.getElementById(
        "document-file-input"
    );

const documentDropZone =
    document.getElementById(
        "document-drop-zone"
    );

const uploadDocumentButton =
    document.getElementById(
        "upload-document-button"
    );

const selectedFileName =
    document.getElementById(
        "selected-file-name"
    );

const uploadProgressContainer =
    document.getElementById(
        "upload-progress-container"
    );

const uploadProgress =
    document.getElementById(
        "upload-progress"
    );

const uploadProgressLabel =
    document.getElementById(
        "upload-progress-label"
    );

const uploadProgressPercent =
    document.getElementById(
        "upload-progress-percent"
    );

const conversationInfo =
    document.getElementById(
        "conversation-info"
    );

const webModeToggle =
    document.getElementById(
        "web-mode-toggle"
    );

const normalModeButton =
    document.getElementById(
        "normal-mode-button"
    );

const agentModeButton =
    document.getElementById(
        "agent-mode-button"
    );

const projectAgentControl =
    document.getElementById(
        "project-agent-control"
    );

const projectAgentSelect =
    document.getElementById(
        "project-agent-select"
    );

const modeText =
    document.getElementById(
        "mode-text"
    );

const statusElement =
    document.getElementById(
        "status"
    );

const sourcesPanel =
    document.getElementById(
        "sources-panel"
    );

const sourcesElement =
    document.getElementById(
        "sources"
    );


const documentIndexStatus =
    new Map();


let selectedDocumentFile = null;


let conversationId = null;

let agentModeEnabled = false;

const agentToolLabels = {
    ego_read_page: "Nettleser",
};


function addMessage(
    role,
    content,
    isError = false
) {
    const message =
        document.createElement("div");

    message.className =
        `message ${role}`;

    if (isError) {
        message.classList.add("error");
    }

    const label =
        document.createElement("div");

    label.className = "message-label";

    label.textContent =
        role === "user"
            ? "Du"
            : "AI";

    const body =
        document.createElement("div");

    body.className =
        "message-content";

    body.textContent = content;

    message.appendChild(label);
    message.appendChild(body);

    messages.appendChild(message);

    message.scrollIntoView({
        behavior: "smooth",
        block: "end",
    });

    return body;
}


function showSources(
    documentSources,
    webSources = []
) {
    sourcesElement.innerHTML = "";

    const hasDocumentSources =
        documentSources
        && documentSources.length > 0;

    const hasWebSources =
        webSources
        && webSources.length > 0;

    if (!hasDocumentSources && !hasWebSources) {
        sourcesPanel.classList.add(
            "hidden"
        );

        return;
    }

    if (hasDocumentSources) {
        const heading =
            document.createElement("div");

        heading.className =
            "source-section-title";
        heading.textContent = "Dokumentkilder";

        sourcesElement.appendChild(heading);

        for (const source of documentSources) {
            const item =
                document.createElement("div");

            item.className = "source";

            const title =
                document.createElement("div");

            title.className =
                "source-title";

            title.textContent =
                source.file_name;

            const metadata =
                document.createElement("div");

            metadata.className =
                "source-metadata";

            const parts = [];

            if (source.page_number !== null) {
                parts.push(
                    `side ${source.page_number}`
                );
            }

            parts.push(
                `del ${source.chunk_index}`
            );

            if (
                typeof source.similarity
                === "number"
            ) {
                parts.push(
                    `likhet ${source.similarity.toFixed(3)}`
                );
            }

            metadata.textContent =
                parts.join(" · ");

            item.appendChild(title);
            item.appendChild(metadata);

            sourcesElement.appendChild(item);
        }
    }

    if (hasWebSources) {
        const heading =
            document.createElement("div");

        heading.className =
            "source-section-title";
        heading.textContent = "Nettkilder";

        sourcesElement.appendChild(heading);

        for (const source of webSources) {
            const item =
                document.createElement("div");

            item.className = "source web-source";

            const sourceUrl =
                String(source.url || "");

            if (/^https?:\/\//i.test(sourceUrl)) {
                const link =
                    document.createElement("a");

                link.className =
                    "web-source-link";
                link.textContent = source.title;
                link.href = sourceUrl;
                link.target = "_blank";
                link.rel = "noopener noreferrer";

                item.appendChild(link);
            } else {
                const title =
                    document.createElement("div");

                title.className =
                    "source-title";
                title.textContent = source.title;

                item.appendChild(title);
            }

            const url =
                document.createElement("div");

            url.className =
                "source-metadata";
            url.textContent = sourceUrl;

            item.appendChild(url);

            sourcesElement.appendChild(item);
        }
    }

    sourcesPanel.classList.remove(
        "hidden"
    );
}


function updateConversationInfo() {
    if (!conversationId) {
        conversationInfo.textContent =
            "Ny samtale";

        return;
    }

    conversationInfo.textContent =
        `Conversation ID: ${conversationId}`;
}


async function checkHealth() {
    try {
        const response = await fetch(
            "/health"
        );

        if (!response.ok) {
            throw new Error(
                "API unavailable"
            );
        }

        statusElement.textContent =
            "API tilkoblet";

        statusElement.classList.add(
            "online"
        );

        statusElement.classList.remove(
            "offline"
        );

    } catch {
        statusElement.textContent =
            "API utilgjengelig";

        statusElement.classList.add(
            "offline"
        );

        statusElement.classList.remove(
            "online"
        );
    }
}


async function loadConversations() {
    try {
        const response = await fetch(
            "/conversations"
        );

        if (!response.ok) {
            throw new Error(
                "Kunne ikke hente samtaler."
            );
        }

        const conversations =
            await response.json();

        renderConversations(
            conversations
        );

    } catch (error) {
        conversationList.innerHTML = "";

        const errorElement =
            document.createElement("div");

        errorElement.className =
            "sidebar-placeholder";

        errorElement.textContent =
            error.message;

        conversationList.appendChild(
            errorElement
        );
    }
}


async function loadMemories() {
    try {
        const response = await fetch(
            "/memories"
        );

        if (!response.ok) {
            throw new Error(
                "Kunne ikke hente langtidsminner."
            );
        }

        const memories =
            await response.json();

        renderMemories(memories);

    } catch (error) {
        memoryList.innerHTML = "";

        const errorElement =
            document.createElement("div");

        errorElement.className =
            "sidebar-placeholder";

        errorElement.textContent =
            error.message;

        memoryList.appendChild(
            errorElement
        );
    }
}


async function loadDocuments() {
    try {
        const response = await fetch(
            "/documents"
        );

        if (!response.ok) {
            throw new Error(
                "Kunne ikke hente dokumenter."
            );
        }

        const documents =
            await response.json();

        renderDocuments(documents);

    } catch (error) {
        documentList.innerHTML = "";

        const message =
            document.createElement("div");

        message.className =
            "sidebar-placeholder";

        message.textContent =
            error.message;

        documentList.appendChild(
            message
        );
    }
}


async function indexDocuments() {
    indexDocumentsButton.disabled =
        true;

    documentStatus.textContent =
        "Indekserer dokumenter...";

    documentStatus.className =
        "panel-status";

    try {
        const response = await fetch(
            "/documents/index",
            {
                method: "POST",
            }
        );

        const data =
            await response.json();

        if (!response.ok) {
            throw new Error(
                data.detail
                || "Indeksering feilet."
            );
        }

        documentIndexStatus.clear();

        let indexedCount = 0;
        let errorCount = 0;

        for (const result of data) {
            documentIndexStatus.set(
                result.file_name,
                result
            );

            if (
                result.status
                === "indexed"
            ) {
                indexedCount += 1;
            } else {
                errorCount += 1;
            }
        }

        if (errorCount === 0) {
            documentStatus.textContent =
                (
                    `${indexedCount} dokumenter ` +
                    "ble indeksert."
                );

            documentStatus.className =
                "panel-status success";
        } else {
            documentStatus.textContent =
                (
                    `${indexedCount} indeksert, ` +
                    `${errorCount} med feil.`
                );

            documentStatus.className =
                "panel-status error";
        }

        await loadDocuments();

    } catch (error) {
        documentStatus.textContent =
            error.message;

        documentStatus.className =
            "panel-status error";

    } finally {
        indexDocumentsButton.disabled =
            false;
    }
}


async function deleteDocument(
    documentId,
    fileName,
    button
) {
    const confirmed = window.confirm(
        (
            `Vil du fjerne "${fileName}" `
            + "fra RAG-indeksen?\n\n"
            + "Originalfilen blir ikke slettet."
        )
    );

    if (!confirmed) {
        return;
    }

    button.disabled = true;

    documentStatus.textContent =
        "Sletter fra indeks...";

    documentStatus.className =
        "panel-status";

    try {
        const response = await fetch(
            `/documents/${documentId}`,
            {
                method: "DELETE",
            }
        );

        const data =
            await response.json();

        if (!response.ok) {
            throw new Error(
                data.detail
                || "Kunne ikke slette dokumentet."
            );
        }

        documentIndexStatus.delete(
            fileName
        );

        documentStatus.textContent =
            "Dokumentet er fjernet fra RAG-indeksen.";

        documentStatus.className =
            "panel-status success";

        await loadDocuments();

    } catch (error) {
        button.disabled = false;

        documentStatus.textContent =
            error.message;

        documentStatus.className =
            "panel-status error";
    }
}


function uploadDocument(file) {
    return new Promise(
        (resolve, reject) => {
            const formData =
                new FormData();

            formData.append(
                "file",
                file
            );

            const request =
                new XMLHttpRequest();

            request.upload.addEventListener(
                "loadstart",
                () => {
                    showUploadProgress(0);
                }
            );

            request.upload.addEventListener(
                "progress",
                (event) => {
                    if (!event.lengthComputable) {
                        return;
                    }

                    const percent =
                        Math.round(
                            (
                                event.loaded
                                / event.total
                            )
                            * 100
                        );

                    showUploadProgress(
                        percent
                    );
                }
            );

            request.upload.addEventListener(
                "load",
                () => {
                    showUploadProgress(100);

                    showIndexingProgress();
                }
            );

            request.addEventListener(
                "load",
                () => {
                    let data;

                    try {
                        data = JSON.parse(
                            request.responseText
                        );
                    } catch {
                        reject(
                            new Error(
                                "Ugyldig respons fra API-et."
                            )
                        );

                        return;
                    }

                    if (
                        request.status >= 200
                        && request.status < 300
                    ) {
                        resolve(data);

                        return;
                    }

                    reject(
                        new Error(
                            data.detail
                            || "Filopplastingen feilet."
                        )
                    );
                }
            );

            request.addEventListener(
                "error",
                () => {
                    reject(
                        new Error(
                            "Nettverksfeil under opplasting."
                        )
                    );
                }
            );

            request.addEventListener(
                "abort",
                () => {
                    reject(
                        new Error(
                            "Opplastingen ble avbrutt."
                        )
                    );
                }
            );

            request.open(
                "POST",
                "/documents/upload"
            );

            request.send(
                formData
            );
        }
    );
}


function resetUploadProgress() {
    uploadProgress.value = 0;

    uploadProgressLabel.textContent =
        "Laster opp...";

    uploadProgressPercent.textContent =
        "0 %";

    uploadProgressContainer.classList.add(
        "hidden"
    );
}


function showUploadProgress(percent) {
    const safePercent = Math.max(
        0,
        Math.min(100, percent)
    );

    uploadProgress.value =
        safePercent;

    uploadProgressPercent.textContent =
        `${safePercent} %`;

    uploadProgressContainer.classList.remove(
        "hidden"
    );
}


function showIndexingProgress() {
    uploadProgress.value = 100;

    uploadProgressLabel.textContent =
        "Indekserer dokument...";

    uploadProgressPercent.textContent =
        "";

    uploadProgressContainer.classList.remove(
        "hidden"
    );
}


async function createMemory(content) {
    const response = await fetch(
        "/memories",
        {
            method: "POST",

            headers: {
                "Content-Type":
                    "application/json",
            },

            body: JSON.stringify({
                content: content,
                category: "general",
            }),
        }
    );

    const data = await response.json();

    if (!response.ok) {
        throw new Error(
            data.detail
            || "Kunne ikke lagre minnet."
        );
    }

    return data;
}


async function deleteMemory(
    memoryId,
    button
) {
    const confirmed = window.confirm(
        "Vil du slette dette minnet?"
    );

    if (!confirmed) {
        return;
    }

    button.disabled = true;

    memoryStatus.textContent =
        "Sletter...";

    memoryStatus.className =
        "panel-status";

    try {
        const response = await fetch(
            `/memories/${memoryId}`,
            {
                method: "DELETE",
            }
        );

        const data = await response.json();

        if (!response.ok) {
            throw new Error(
                data.detail
                || "Kunne ikke slette minnet."
            );
        }

        memoryStatus.textContent =
            "Minnet er slettet.";

        memoryStatus.className =
            "panel-status success";

        await loadMemories();

    } catch (error) {
        button.disabled = false;

        memoryStatus.textContent =
            error.message;

        memoryStatus.className =
            "panel-status error";
    }
}


function renderMemories(memories) {
    memoryList.innerHTML = "";

    if (!memories || memories.length === 0) {
        const empty =
            document.createElement("div");

        empty.className =
            "sidebar-placeholder";

        empty.textContent =
            "Ingen langtidsminner lagret.";

        memoryList.appendChild(empty);

        return;
    }

    for (const memory of memories) {
        const item =
            document.createElement("div");

        item.className = "memory-item";

        const category =
            document.createElement("div");

        category.className =
            "memory-category";

        category.textContent =
            memory.category;

        const content =
            document.createElement("div");

        content.className =
            "memory-content";

        content.textContent =
            memory.content;

        const actions =
            document.createElement("div");

        actions.className =
            "memory-actions";

        const deleteButton =
            document.createElement("button");

        deleteButton.type = "button";

        deleteButton.className =
            "delete-button";

        deleteButton.textContent =
            "Slett";

        deleteButton.addEventListener(
            "click",
            () => {
                deleteMemory(
                    memory.id,
                    deleteButton
                );
            }
        );

        actions.appendChild(
            deleteButton
        );

        item.appendChild(category);
        item.appendChild(content);
        item.appendChild(actions);

        memoryList.appendChild(item);
    }
}


function getDocumentType(fileName) {
    const extension =
        fileName
            .split(".")
            .pop()
            .toLowerCase();

    if (extension === "pdf") {
        return {
            label: "PDF",
            className: "pdf",
        };
    }

    if (extension === "md") {
        return {
            label: "MARKDOWN",
            className: "markdown",
        };
    }

    return {
        label: "TXT",
        className: "text",
    };
}


function isSupportedDocument(file) {
    if (!file || !file.name) {
        return false;
    }

    const extension =
        file.name
            .split(".")
            .pop()
            .toLowerCase();

    return [
        "txt",
        "md",
        "pdf",
    ].includes(extension);
}


function selectDocumentFile(file) {
    resetUploadProgress();

    documentDropZone.classList.remove(
        "invalid"
    );

    if (!file) {
        selectedDocumentFile = null;

        selectedFileName.textContent =
            "Ingen fil valgt";

        selectedFileName.classList.remove(
            "has-file"
        );

        uploadDocumentButton.disabled =
            true;

        return;
    }

    if (!isSupportedDocument(file)) {
        selectedDocumentFile = null;

        selectedFileName.textContent =
            "Ugyldig filtype";

        selectedFileName.classList.remove(
            "has-file"
        );

        documentDropZone.classList.add(
            "invalid"
        );

        documentStatus.textContent =
            "Bare TXT, Markdown og PDF støttes.";

        documentStatus.className =
            "panel-status error";

        uploadDocumentButton.disabled =
            true;

        return;
    }

    selectedDocumentFile = file;

    selectedFileName.textContent =
        file.name;

    selectedFileName.classList.add(
        "has-file"
    );

    documentStatus.textContent = "";

    documentStatus.className =
        "panel-status";

    uploadDocumentButton.disabled =
        false;
}


function renderDocuments(documents) {
    documentList.innerHTML = "";

    if (
        !documents
        || documents.length === 0
    ) {
        const empty =
            document.createElement("div");

        empty.className =
            "sidebar-placeholder";

        empty.textContent =
            "Ingen dokumenter er indeksert.";

        documentList.appendChild(empty);

        return;
    }

    for (const documentEntry of documents) {
        const item =
            document.createElement("div");

        item.className =
            "document-item";

        const header =
            document.createElement("div");

        header.className =
            "document-header";

        const name =
            document.createElement("div");

        name.className =
            "document-name";

        name.textContent =
            documentEntry.file_name;

        header.appendChild(name);

        const meta =
            document.createElement("div");

        meta.className =
            "document-meta";

        const chunkWord =
            documentEntry.chunk_count === 1
                ? "chunk"
                : "chunks";

        const pageDescription =
            documentEntry.page_count === null
                ? ""
                : ` · ${documentEntry.page_count} sider`;

        meta.textContent =
            (
                `${documentEntry.chunk_count} ${chunkWord}`
                + pageDescription
            );

        const badges =
            document.createElement("div");

        badges.className =
            "document-badges";

        const fileType =
            getDocumentType(
                documentEntry.file_name
            );

        const typeBadge =
            document.createElement("span");

        typeBadge.className =
            (
                "document-badge "
                + fileType.className
            );

        typeBadge.textContent =
            fileType.label;

        badges.appendChild(
            typeBadge
        );

        if (documentEntry.used_ocr) {
            const ocrBadge =
                document.createElement(
                    "span"
                );

            ocrBadge.className =
                "document-badge ocr";

            ocrBadge.textContent =
                "OCR";

            badges.appendChild(
                ocrBadge
            );
        }

        const actions =
            document.createElement("div");

        actions.className =
            "document-actions";

        const detailButton =
            document.createElement("button");

        detailButton.type = "button";
        detailButton.className =
            "document-detail-button";
        detailButton.textContent =
            "Vis detaljer";
        detailButton.setAttribute(
            "aria-expanded",
            "false"
        );

        const detailPanel =
            document.createElement("div");

        detailPanel.className =
            "document-details hidden";

        detailButton.addEventListener(
            "click",
            async () => {
                if (
                    !detailPanel.classList.contains(
                        "hidden"
                    )
                ) {
                    detailPanel.classList.add(
                        "hidden"
                    );
                    detailButton.textContent =
                        "Vis detaljer";
                    detailButton.setAttribute(
                        "aria-expanded",
                        "false"
                    );
                    return;
                }

                detailButton.disabled = true;

                try {
                    const response = await fetch(
                        `/documents/${documentEntry.id}`
                    );
                    const details =
                        await response.json();

                    if (!response.ok) {
                        throw new Error(
                            details.detail
                            || "Kunne ikke laste dokumentdetaljer."
                        );
                    }

                    renderDocumentDetails(
                        detailPanel,
                        details
                    );
                    detailPanel.classList.remove(
                        "hidden"
                    );
                    detailButton.textContent =
                        "Skjul detaljer";
                    detailButton.setAttribute(
                        "aria-expanded",
                        "true"
                    );
                } catch (error) {
                    documentStatus.textContent =
                        error.message;
                    documentStatus.className =
                        "panel-status error";
                } finally {
                    detailButton.disabled = false;
                }
            }
        );

        const deleteButton =
            document.createElement("button");

        deleteButton.type = "button";

        deleteButton.className =
            "delete-button";

        deleteButton.textContent =
            "Slett fra indeks";

        deleteButton.addEventListener(
            "click",
            () => {
                deleteDocument(
                    documentEntry.id,
                    documentEntry.file_name,
                    deleteButton
                );
            }
        );

        actions.appendChild(detailButton);
        actions.appendChild(
            deleteButton
        );

        item.appendChild(header);
        item.appendChild(meta);
        item.appendChild(badges);
        item.appendChild(actions);
        item.appendChild(detailPanel);

        documentList.appendChild(item);
    }
}


function renderDocumentDetails(
    panel,
    details
) {
    panel.innerHTML = "";

    const metadata =
        document.createElement("div");
    metadata.className =
        "document-detail-meta";
    metadata.textContent = [
        details.page_count === null
            ? "Sidetall ikke tilgjengelig"
            : `${details.page_count} sider`,
        details.extraction_method === "legacy"
            ? "Filstørrelse ukjent"
            : `${details.file_size} bytes`,
        `Uttrekk: ${details.extraction_method}`,
        details.extraction_method === "legacy"
            ? "OCR-status ukjent"
            : details.used_ocr
                ? `OCR på side ${details.ocr_pages.join(", ")}`
                : "OCR ikke brukt",
    ].join(" · ");
    panel.appendChild(metadata);

    for (const chunk of details.chunks) {
        const chunkElement =
            document.createElement("section");
        chunkElement.className =
            "document-chunk";

        const heading =
            document.createElement("h3");
        heading.textContent =
            chunk.page_number === null
                ? `Chunk ${chunk.chunk_index + 1}`
                : (
                    `Chunk ${chunk.chunk_index + 1}`
                    + ` · Side ${chunk.page_number}`
                );

        const content =
            document.createElement("div");
        content.className =
            "document-chunk-content";
        content.textContent = chunk.content;

        chunkElement.appendChild(heading);
        chunkElement.appendChild(content);
        panel.appendChild(chunkElement);
    }
}


function renderConversations(
    conversations
) {
    conversationList.innerHTML = "";

    if (
        !conversations
        || conversations.length === 0
    ) {
        const empty =
            document.createElement("div");

        empty.className =
            "sidebar-placeholder";

        empty.textContent =
            "Ingen lagrede samtaler.";

        conversationList.appendChild(
            empty
        );

        return;
    }

    for (const conversation of conversations) {
        const button =
            document.createElement("button");

        button.type = "button";

        button.className =
            "conversation-item";

        button.dataset.conversationId =
            conversation.id;

        const title =
            document.createElement("div");

        title.className =
            "conversation-title";

        title.textContent =
            conversation.first_message
            || "Samtale";

        const metadata =
            document.createElement("div");

        metadata.className =
            "conversation-meta";

        metadata.textContent =
            `${conversation.message_count} meldinger`;

        button.appendChild(title);
        button.appendChild(metadata);

        button.addEventListener(
            "click",
            () => {
                loadConversation(
                    conversation.id
                );
            }
        );

        conversationList.appendChild(
            button
        );
    }

    updateActiveConversation();
}


async function loadConversation(
    selectedConversationId
) {
    try {
        const response = await fetch(
            (
                "/conversations/"
                + encodeURIComponent(
                    selectedConversationId
                )
                + "/messages"
            )
        );

        if (!response.ok) {
            throw new Error(
                "Kunne ikke laste samtalen."
            );
        }

        const storedMessages =
            await response.json();

        conversationId =
            selectedConversationId;

        messages.innerHTML = "";

        sourcesElement.innerHTML = "";

        sourcesPanel.classList.add(
            "hidden"
        );

        for (
            const storedMessage
            of storedMessages
        ) {
            if (
                storedMessage.role
                !== "user"
                && storedMessage.role
                !== "assistant"
            ) {
                continue;
            }

            addMessage(
                storedMessage.role,
                storedMessage.content
            );
        }

        updateConversationInfo();

        updateActiveConversation();

        input.focus();

    } catch (error) {
        addMessage(
            "assistant",
            `Feil: ${error.message}`,
            true
        );
    }
}


async function sendStreamingMessage(
    message,
    onChunk
) {
    const payload = {
        message: message,
        conversation_id: conversationId,
        web_enabled: webModeToggle.checked,
    };

    const response = await fetch(
        "/chat/stream",
        {
            method: "POST",

            headers: {
                "Content-Type":
                    "application/json",
            },

            body: JSON.stringify(payload),
        }
    );

    if (!response.ok) {
        const data = await response.json();
        const detail =
            data.detail
            || "Ukjent API-feil.";

        throw new Error(detail);
    }

    if (!response.body) {
        throw new Error(
            "Nettleseren støtter ikke strømmede svar."
        );
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let bufferedText = "";
    let result = null;

    function processLine(line) {
        if (!line.trim()) {
            return;
        }

        let event;

        try {
            event = JSON.parse(line);
        } catch {
            throw new Error(
                "Ugyldig strømmet respons fra API-et."
            );
        }

        if (event.type === "chunk") {
            onChunk(event.content);
            return;
        }

        if (event.type === "error") {
            if (event.conversation_id) {
                conversationId =
                    event.conversation_id;
                updateConversationInfo();
            }

            throw new Error(event.detail);
        }

        if (event.type === "done") {
            result = event;
            return;
        }

        throw new Error(
            "Ukjent hendelse i strømmet respons."
        );
    }

    while (true) {
        const { value, done } = await reader.read();
        bufferedText += decoder.decode(
            value || new Uint8Array(),
            { stream: !done }
        );

        let newlineIndex =
            bufferedText.indexOf("\n");

        while (newlineIndex !== -1) {
            processLine(
                bufferedText.slice(0, newlineIndex)
            );
            bufferedText =
                bufferedText.slice(newlineIndex + 1);
            newlineIndex =
                bufferedText.indexOf("\n");
        }

        if (done) {
            break;
        }
    }

    if (bufferedText.trim()) {
        processLine(bufferedText);
    }

    if (!result) {
        throw new Error(
            "Strømmen ble avsluttet før svaret var ferdig."
        );
    }

    return result;
}

async function sendAgentMessage(
    message,
    agentId = null
) {
    const response = await fetch(
        "/agent/chat",
        {
            method: "POST",

            headers: {
                "Content-Type":
                    "application/json",
            },

            body: JSON.stringify({
                message: message,
                ...(agentId
                    ? { agent_id: agentId }
                    : {}),
            }),
        }
    );

    const data = await response.json();

    if (!response.ok) {
        throw new Error(
            data.detail || "Ukjent API-feil."
        );
    }

    return data;
}

function showAgentMetadata(
    assistantBody,
    rounds,
    tools
) {
    const metadata =
        document.createElement("div");

    metadata.className = "agent-metadata";

    const roundLabel =
        rounds === 1 ? "runde" : "runder";

    const toolLabels = [
        ...new Set(
            tools.map(
                (tool) =>
                    agentToolLabels[tool.name]
                    || tool.name
            )
        ),
    ];

    metadata.textContent =
        `Agent · ${rounds} ${roundLabel}`
        + (
            toolLabels.length
                ? ` · ${toolLabels.join(", ")}`
                : ""
        );

    assistantBody.parentElement.appendChild(
        metadata
    );
}

function setAgentMode(enabled) {
    agentModeEnabled = enabled;

    projectAgentControl.hidden = !enabled;
    projectAgentSelect.disabled = !enabled;

    if (enabled) {
        showSources([], []);
    }

    normalModeButton.setAttribute(
        "aria-pressed",
        String(!enabled)
    );
    agentModeButton.setAttribute(
        "aria-pressed",
        String(enabled)
    );

    webModeToggle.disabled = enabled;
    webModeToggle
        .closest(".mode-switch")
        .classList.toggle("disabled", enabled);

    modeText.textContent = enabled
        ? "Agent"
        : webModeToggle.checked
            ? "Web"
            : "Lokal";
}


form.addEventListener(
    "submit",
    async (event) => {
        event.preventDefault();

        const message =
            input.value.trim();

        if (!message) {
            return;
        }

        addMessage(
            "user",
            message
        );

        input.value = "";

        sendButton.disabled = true;
        input.disabled = true;
        normalModeButton.disabled = true;
        agentModeButton.disabled = true;

        let assistantBody = null;
        const usingAgentMode = agentModeEnabled;
        try {
            if (usingAgentMode) {
                assistantBody = addMessage(
                    "assistant",
                    "Agenten arbeider ..."
                );

                const result =
                    await sendAgentMessage(
                        message,
                        projectAgentSelect.value
                    );

                assistantBody.textContent =
                    result.content;

                showAgentMetadata(
                    assistantBody,
                    result.rounds,
                    result.tools
                );

                await loadConversations();
                showSources([], []);
            } else {
                assistantBody = addMessage(
                    "assistant",
                    ""
                );
                const result =
                    await sendStreamingMessage(
                        message,
                        (content) => {
                            assistantBody.textContent +=
                                content;
                            assistantBody.scrollIntoView({
                                behavior: "smooth",
                                block: "end",
                            });
                        }
                    );

                conversationId =
                    result.conversation_id;

                updateConversationInfo();

                await loadConversations();

                showSources(
                    result.sources,
                    result.web_sources
                );
            }

        } catch (error) {
            if (usingAgentMode && assistantBody) {
                assistantBody.textContent =
                    `Feil: ${error.message}`;
                assistantBody.parentElement.classList.add(
                    "error"
                );
            } else {
                addMessage(
                    "assistant",
                    `Feil: ${error.message}`,
                    true
                );
            }

        } finally {
            sendButton.disabled = false;
            input.disabled = false;
            normalModeButton.disabled = false;
            agentModeButton.disabled = false;

            input.focus();
        }
    }
);


documentFileInput.addEventListener(
    "change",
    () => {
        selectDocumentFile(
            documentFileInput.files[0]
        );
    }
);


documentDropZone.addEventListener(
    "click",
    (event) => {
        if (event.target !== documentFileInput) {
            documentFileInput.click();
        }
    }
);


documentDropZone.addEventListener(
    "keydown",
    (event) => {
        if (
            event.key === "Enter"
            || event.key === " "
        ) {
            event.preventDefault();

            documentFileInput.click();
        }
    }
);


documentDropZone.addEventListener(
    "dragover",
    (event) => {
        event.preventDefault();

        event.dataTransfer.dropEffect =
            "copy";

        documentDropZone.classList.add(
            "dragging"
        );
    }
);


documentDropZone.addEventListener(
    "dragleave",
    () => {
        documentDropZone.classList.remove(
            "dragging"
        );
    }
);


documentDropZone.addEventListener(
    "drop",
    (event) => {
        event.preventDefault();

        documentDropZone.classList.remove(
            "dragging"
        );

        const files =
            event.dataTransfer.files;

        if (!files || files.length === 0) {
            return;
        }

        selectDocumentFile(
            files[0]
        );

        if (
            files.length > 1
            && selectedDocumentFile
        ) {
            documentStatus.textContent =
                (
                    "Velg én fil om gangen. "
                    + "Bare den første filen ble valgt."
                );

            documentStatus.className =
                "panel-status error";
        }
    }
);


window.addEventListener(
    "dragover",
    (event) => {
        event.preventDefault();
    }
);


window.addEventListener(
    "drop",
    (event) => {
        event.preventDefault();
    }
);


documentUploadForm.addEventListener(
    "submit",
    async (event) => {
        event.preventDefault();

        const file = selectedDocumentFile;

        if (!file) {
            documentStatus.textContent =
                "Velg en fil først.";

            documentStatus.className =
                "panel-status error";

            return;
        }

        uploadDocumentButton.disabled =
            true;

        documentFileInput.disabled =
            true;

        documentStatus.textContent =
            `Laster opp ${file.name}...`;

        documentStatus.className =
            "panel-status";

        try {
            resetUploadProgress();

            const result =
                await uploadDocument(file);

            documentStatus.textContent =
                (
                    `${result.file_name} ble lastet `
                    + `opp og indeksert i `
                    + `${result.chunk_count} chunks.`
                );

            documentStatus.className =
                "panel-status success";

            uploadProgressLabel.textContent =
                "Ferdig";

            uploadProgressPercent.textContent =
                "100 %";

            uploadProgress.value = 100;

            selectedDocumentFile = null;

            documentFileInput.value = "";

            selectedFileName.textContent =
                "Ingen fil valgt";

            selectedFileName.classList.remove(
                "has-file"
            );

            await loadDocuments();

        } catch (error) {
            documentStatus.textContent =
                error.message;

            documentStatus.className =
                "panel-status error";

            uploadProgressLabel.textContent =
                "Feil";

        } finally {
            uploadDocumentButton.disabled =
                selectedDocumentFile === null;

            documentFileInput.disabled =
                false;
        }
    }
);


memoryForm.addEventListener(
    "submit",
    async (event) => {
        event.preventDefault();

        const content =
            memoryInput.value.trim();

        if (!content) {
            return;
        }

        addMemoryButton.disabled = true;
        memoryInput.disabled = true;

        memoryStatus.textContent =
            "Lagrer...";

        memoryStatus.className =
            "panel-status";

        try {
            await createMemory(content);

            memoryInput.value = "";

            memoryStatus.textContent =
                "Minnet er lagret.";

            memoryStatus.className =
                "panel-status success";

            await loadMemories();

        } catch (error) {
            memoryStatus.textContent =
                error.message;

            memoryStatus.className =
                "panel-status error";

        } finally {
            addMemoryButton.disabled = false;
            memoryInput.disabled = false;

            memoryInput.focus();
        }
    }
);


input.addEventListener(
    "keydown",
    (event) => {
        if (
            event.key === "Enter"
            && !event.shiftKey
        ) {
            event.preventDefault();

            form.requestSubmit();
        }
    }
);


function updateActiveConversation() {
    const items =
        conversationList.querySelectorAll(
            ".conversation-item"
        );

    for (const item of items) {
        const isActive =
            item.dataset.conversationId
            === conversationId;

        item.classList.toggle(
            "active",
            isActive
        );
    }
}


function startNewConversation() {
    conversationId = null;

    messages.innerHTML = "";

    sourcesElement.innerHTML = "";

    sourcesPanel.classList.add(
        "hidden"
    );

    updateConversationInfo();

    updateActiveConversation();

    addMessage(
        "assistant",
        "Ny samtale startet. Hva vil du snakke om?"
    );

    input.focus();
}


newChatButton.addEventListener(
    "click",
    startNewConversation
);

webModeToggle.addEventListener(
    "change",
    () => {
        if (!agentModeEnabled) {
            modeText.textContent =
                webModeToggle.checked
                    ? "Web"
                    : "Lokal";
        }
    }
);

normalModeButton.addEventListener(
    "click",
    () => setAgentMode(false)
);

agentModeButton.addEventListener(
    "click",
    () => setAgentMode(true)
);

sidebarNewChatButton.addEventListener(
    "click",
    startNewConversation
);

indexDocumentsButton.addEventListener(
    "click",
    indexDocuments
);


async function initializeSession() {
    try {
        const response = await fetch("/auth/session");
        if (response.ok) {
            showApp();
        } else if (response.status === 401) {
            showLogin("Logg inn for å fortsette.");
        } else {
            showLogin("Kunne ikke kontrollere innloggingen.");
        }
    } catch (error) {
        showLogin("Kunne ikke kontakte serveren.");
    }
}

initializeSession();