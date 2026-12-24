(function () {
    "use strict";

    const uploadForm = document.getElementById("uploadForm");
    const submissionTitleInput = document.getElementById("submissionTitle");
    const websiteUrlInput = document.getElementById("websiteUrl");
    const submissionNotesInput = document.getElementById("submissionNotes");
    const screenshotInput = document.getElementById("screenshot");
    const previewContainer = document.getElementById("previewContainer");
    const previewMeta = document.getElementById("previewMeta");
    const previewImg = document.getElementById("preview");
    const uploadStatus = document.getElementById("uploadStatus");
    const uploadBtn = document.getElementById("uploadBtn");
    const selectedSummary = document.getElementById("selectedSummary");
    const uploadedFilesContainer = document.getElementById("uploadedFilesContainer");
    const liveAnnouncer = document.getElementById("liveAnnouncer");

    const statTotalSubmissions = document.getElementById("statTotalSubmissions");
    const statPendingReview = document.getElementById("statPendingReview");
    const statScreenshots = document.getElementById("statScreenshots");
    const statTotalFiles = document.getElementById("statTotalFiles");
    const statStorageSize = document.getElementById("statStorageSize");

    const fileInputs = uploadForm
        ? Array.from(uploadForm.querySelectorAll('input[type="file"]'))
        : [];

    let previewObjectUrl = null;
    let announceTimer = null;
    let keepStatusOnReset = false;

    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.content) {
            return meta.content;
        }
        const hidden = uploadForm?.querySelector('input[name="csrf_token"]');
        return hidden ? hidden.value : "";
    }

    function formatBytes(bytes) {
        if (bytes < 1024) {
            return `${bytes} B`;
        }
        if (bytes < 1024 * 1024) {
            return `${(bytes / 1024).toFixed(1)} KB`;
        }
        return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
    }

    function getFileExtension(filename) {
        const lastDot = filename.lastIndexOf(".");
        if (lastDot === -1) {
            return "";
        }
        return filename.slice(lastDot).toLowerCase();
    }

    function isSafeSameOriginPath(url) {
        return typeof url === "string" && url.startsWith("/") && !url.startsWith("//");
    }

    function announcePolite(message) {
        if (!liveAnnouncer) {
            return;
        }
        clearTimeout(announceTimer);
        liveAnnouncer.textContent = "";
        announceTimer = setTimeout(() => {
            liveAnnouncer.textContent = message;
        }, 200);
    }

    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) {
            node.className = className;
        }
        if (text !== undefined && text !== null) {
            node.textContent = String(text);
        }
        return node;
    }

    function updateStatsUI(stats) {
        if (!stats) {
            return;
        }
        if (statTotalSubmissions) {
            statTotalSubmissions.textContent = String(stats.total_submissions);
        }
        if (statPendingReview) {
            statPendingReview.textContent = String(stats.pending_review);
        }
        if (statScreenshots) {
            statScreenshots.textContent = String(stats.screenshots_uploaded);
        }
        if (statTotalFiles) {
            statTotalFiles.textContent = String(stats.total_files);
        }
        if (statStorageSize && stats.total_size_label) {
            statStorageSize.textContent = `${stats.total_size_label} total`;
        }
    }

    function setErrorLink(inputEl, shown) {
        const errorId = inputEl?.dataset?.error;
        if (!errorId) {
            return;
        }
        const current = (inputEl.getAttribute("aria-describedby") || "")
            .split(/\s+/)
            .filter((id) => id && id !== errorId);
        if (shown) {
            current.push(errorId);
        }
        if (current.length > 0) {
            inputEl.setAttribute("aria-describedby", current.join(" "));
        } else {
            inputEl.removeAttribute("aria-describedby");
        }
    }

    function setFieldError(inputEl, message) {
        if (!inputEl) {
            return;
        }
        const errorEl = inputEl.dataset.error ? document.getElementById(inputEl.dataset.error) : null;
        if (message) {
            inputEl.setAttribute("aria-invalid", "true");
            if (errorEl) {
                errorEl.textContent = message;
                errorEl.classList.remove("is-hidden");
            }
            setErrorLink(inputEl, true);
        } else {
            inputEl.setAttribute("aria-invalid", "false");
            if (errorEl) {
                errorEl.textContent = "";
                errorEl.classList.add("is-hidden");
            }
            setErrorLink(inputEl, false);
        }
    }

    function showStatus(type, title, details) {
        if (!uploadStatus) {
            return;
        }
        uploadStatus.classList.remove("is-hidden", "is-success", "is-error", "is-info");
        if (type === "success") {
            uploadStatus.classList.add("is-success");
            uploadStatus.setAttribute("role", "status");
        } else if (type === "error") {
            uploadStatus.classList.add("is-error");
            uploadStatus.setAttribute("role", "alert");
        } else {
            uploadStatus.classList.add("is-info");
            uploadStatus.setAttribute("role", "status");
        }

        const fragment = document.createDocumentFragment();
        fragment.appendChild(el("p", "status-title", title));

        if (Array.isArray(details) && details.length > 0) {
            const list = el("ul", "status-list");
            details.forEach((msg) => list.appendChild(el("li", "", msg)));
            fragment.appendChild(list);
        }

        uploadStatus.replaceChildren(fragment);
        announcePolite(title);
    }

    function hideStatus() {
        if (!uploadStatus) {
            return;
        }
        uploadStatus.classList.add("is-hidden");
        uploadStatus.classList.remove("is-success", "is-error", "is-info");
        uploadStatus.replaceChildren();
    }

    function clearPreview() {
        if (previewObjectUrl) {
            URL.revokeObjectURL(previewObjectUrl);
            previewObjectUrl = null;
        }
        if (previewImg) {
            previewImg.removeAttribute("src");
            previewImg.classList.add("is-hidden");
        }
        if (previewMeta) {
            previewMeta.textContent = "";
        }
        if (previewContainer) {
            previewContainer.classList.add("is-hidden");
        }
    }

    function updatePreview(file) {
        clearPreview();
        if (!file || !previewImg) {
            return;
        }
        previewObjectUrl = URL.createObjectURL(file);
        previewImg.src = previewObjectUrl;
        previewImg.classList.remove("is-hidden");
        if (previewMeta) {
            previewMeta.textContent = `${file.name} (${formatBytes(file.size)})`;
        }
        if (previewContainer) {
            previewContainer.classList.remove("is-hidden");
        }
    }

    function validateFileInput(input) {
        const file = input.files?.[0];
        if (!file) {
            setFieldError(input, "");
            return null;
        }

        const label = input.dataset.label || "File";
        const allowedExts = (input.dataset.allowedExts || "")
            .split(",")
            .map((ext) => ext.trim().toLowerCase())
            .filter(Boolean);
        const maxBytes = Number(input.dataset.maxBytes || 0);
        const maxLabel = input.dataset.maxLabel || formatBytes(maxBytes);
        const ext = getFileExtension(file.name);

        if (allowedExts.length > 0 && !allowedExts.includes(ext)) {
            const msg = `${label}: '${file.name}' is not supported. Allowed: ${allowedExts.join(", ")}.`;
            setFieldError(input, msg);
            return msg;
        }

        if (file.size === 0) {
            const msg = `${label}: '${file.name}' is empty. Please choose a non-empty file.`;
            setFieldError(input, msg);
            return msg;
        }

        if (maxBytes > 0 && file.size > maxBytes) {
            const msg = `${label}: '${file.name}' exceeds the ${maxLabel} limit.`;
            setFieldError(input, msg);
            return msg;
        }

        setFieldError(input, "");
        return null;
    }

    function validateUrlInput() {
        if (!websiteUrlInput) {
            return null;
        }
        const value = websiteUrlInput.value.trim();
        if (!value) {
            setFieldError(websiteUrlInput, "");
            return null;
        }
        try {
            const parsed = new URL(value);
            if ((parsed.protocol !== "http:" && parsed.protocol !== "https:") || !parsed.hostname) {
                const msg = "Website URL must start with http:// or https:// and include a valid domain.";
                setFieldError(websiteUrlInput, msg);
                return msg;
            }
        } catch (_err) {
            const msg = "Please enter a valid URL starting with http:// or https://.";
            setFieldError(websiteUrlInput, msg);
            return msg;
        }
        setFieldError(websiteUrlInput, "");
        return null;
    }

    function validateMaxLength(inputEl, label) {
        if (!inputEl) {
            return null;
        }
        const maxLen = Number(inputEl.getAttribute("maxlength") || 0);
        const val = inputEl.value.trim();
        if (maxLen > 0 && val.length > maxLen) {
            const msg = `${label} must be ${maxLen} characters or fewer.`;
            setFieldError(inputEl, msg);
            return msg;
        }
        setFieldError(inputEl, "");
        return null;
    }

    function updateFileMeta(input) {
        const metaEl = document.getElementById(`${input.id}-meta`);
        const nameEl = document.getElementById(`${input.id}-name`);
        const sizeEl = document.getElementById(`${input.id}-size`);
        const file = input.files?.[0];

        if (!metaEl || !nameEl || !sizeEl) {
            return;
        }

        if (file) {
            nameEl.textContent = file.name;
            sizeEl.textContent = formatBytes(file.size);
            metaEl.classList.remove("is-hidden");
        } else {
            nameEl.textContent = "";
            sizeEl.textContent = "";
            metaEl.classList.add("is-hidden");
        }
    }

    function updateSelectedSummary() {
        if (!selectedSummary) {
            return;
        }
        let count = 0;
        let totalBytes = 0;
        fileInputs.forEach((input) => {
            const file = input.files?.[0];
            if (file) {
                count += 1;
                totalBytes += file.size;
            }
        });
        selectedSummary.textContent = count === 0
            ? "No files selected yet."
            : `${count} file(s) selected (${formatBytes(totalBytes)} total)`;
    }

    function ensureEmptySubmissionsState() {
        if (!uploadedFilesContainer) {
            return;
        }
        const remainingCards = uploadedFilesContainer.querySelectorAll(".batch-card").length;
        let emptyMsg = document.getElementById("emptyUploadsMessage");
        if (remainingCards === 0) {
            if (!emptyMsg) {
                emptyMsg = el(
                    "p",
                    "empty-state",
                    "No submissions yet. Submit a website URL or screenshot above to create a report."
                );
                emptyMsg.id = "emptyUploadsMessage";
                uploadedFilesContainer.appendChild(emptyMsg);
            }
        } else if (emptyMsg) {
            emptyMsg.remove();
        }
    }

    function buildSubmissionCard(batch) {
        const card = el("article", "batch-card");
        card.dataset.batchId = batch.id;

        const header = el("header", "batch-header");
        const titleGroup = el("div", "batch-title-group");

        const titleRow = el("div", "title-with-badge");
        titleRow.appendChild(el("h3", "batch-title", batch.submission_title || `Submission ${batch.short_id}`));
        titleRow.appendChild(el("span", "status-pill status-pending", batch.review_status || "Pending review"));
        titleGroup.appendChild(titleRow);

        titleGroup.appendChild(
            el(
                "span",
                "batch-meta",
                `ID: ${batch.short_id} \u2022 ${batch.created_label} \u2022 ${batch.file_count} file(s) \u2022 ${batch.total_size_label}`
            )
        );
        if (batch.website_url) {
            titleGroup.appendChild(el("span", "batch-url", `URL: ${batch.website_url}`));
        }
        if (batch.notes) {
            titleGroup.appendChild(el("span", "batch-notes", `Notes: ${batch.notes}`));
        }
        header.appendChild(titleGroup);

        const actions = el("div", "file-actions");
        if (isSafeSameOriginPath(batch.report_url)) {
            const viewLink = el("a", "btn-link", "View Report");
            viewLink.href = batch.report_url;
            actions.appendChild(viewLink);
        }
        if (isSafeSameOriginPath(batch.report_download_json_url)) {
            const jsonLink = el("a", "btn-link", "JSON");
            jsonLink.href = batch.report_download_json_url;
            actions.appendChild(jsonLink);
        }
        if (isSafeSameOriginPath(batch.report_download_txt_url)) {
            const txtLink = el("a", "btn-link", "TXT");
            txtLink.href = batch.report_download_txt_url;
            actions.appendChild(txtLink);
        }
        if (isSafeSameOriginPath(batch.delete_url)) {
            const delForm = el("form", "inline-form delete-batch-form");
            delForm.action = batch.delete_url;
            delForm.method = "POST";
            delForm.dataset.batchId = batch.id;

            const csrfInput = el("input");
            csrfInput.type = "hidden";
            csrfInput.name = "csrf_token";
            csrfInput.value = getCsrfToken();

            const nextInput = el("input");
            nextInput.type = "hidden";
            nextInput.name = "next";
            nextInput.value = "dashboard";

            const delBtn = el("button", "btn-danger-outline", "Delete");
            delBtn.type = "submit";

            delForm.append(csrfInput, nextInput, delBtn);
            actions.appendChild(delForm);
        }
        header.appendChild(actions);
        card.appendChild(header);

        if (Array.isArray(batch.files) && batch.files.length > 0) {
            const list = el("ul", "file-list");
            batch.files.forEach((file) => {
                const row = el("li", "file-row");
                row.dataset.fileId = String(file.id);

                const info = el("div", "file-info");
                info.appendChild(el("span", `type-pill type-${file.category}`, String(file.category || "file").toUpperCase()));
                info.appendChild(el("span", "file-original", file.original_filename));

                const parts = [file.size_label];
                if (file.width && file.height) {
                    parts.push(`${file.width}\u00d7${file.height} px`);
                }
                if (file.sha256_short) {
                    parts.push(`SHA-256: ${file.sha256_short}`);
                }
                info.appendChild(el("span", "file-details", parts.join(" \u2022 ")));
                row.appendChild(info);

                const fileActions = el("div", "file-actions");
                if (isSafeSameOriginPath(file.download_url)) {
                    const dlLink = el("a", "btn-link btn-compact", "Download File");
                    dlLink.href = file.download_url;
                    fileActions.appendChild(dlLink);
                }
                if (isSafeSameOriginPath(file.delete_url)) {
                    const rmForm = el("form", "inline-form delete-file-form");
                    rmForm.action = file.delete_url;
                    rmForm.method = "POST";
                    rmForm.dataset.fileId = String(file.id);

                    const csrfInput = el("input");
                    csrfInput.type = "hidden";
                    csrfInput.name = "csrf_token";
                    csrfInput.value = getCsrfToken();

                    const nextInput = el("input");
                    nextInput.type = "hidden";
                    nextInput.name = "next";
                    nextInput.value = "dashboard";

                    const rmBtn = el("button", "btn-danger btn-compact", "Remove");
                    rmBtn.type = "submit";

                    rmForm.append(csrfInput, nextInput, rmBtn);
                    fileActions.appendChild(rmForm);
                }
                row.appendChild(fileActions);

                if (file.is_image && isSafeSameOriginPath(file.preview_url)) {
                    const savedPreview = el("div", "saved-preview");
                    const img = el("img", "saved-screenshot-img");
                    img.src = file.preview_url;
                    img.alt = `Uploaded screenshot ${file.original_filename}`;
                    img.loading = "lazy";
                    savedPreview.appendChild(img);
                    row.appendChild(savedPreview);
                }
                list.appendChild(row);
            });
            card.appendChild(list);
        } else {
            card.appendChild(
                el(
                    "p",
                    "batch-empty",
                    `URL-only submission (no files uploaded). Status: ${batch.review_status || "Pending review"}.`
                )
            );
        }

        return card;
    }

    // Wire up file inputs (selection chips, validation, screenshot preview).
    fileInputs.forEach((input) => {
        input.addEventListener("change", () => {
            updateFileMeta(input);
            const errorMsg = validateFileInput(input);
            if (input === screenshotInput) {
                const file = input.files?.[0];
                if (file && !errorMsg) {
                    updatePreview(file);
                } else {
                    clearPreview();
                }
            }
            updateSelectedSummary();
        });
    });

    // Clear buttons per file input.
    document.querySelectorAll("[data-clear-for]").forEach((btn) => {
        btn.addEventListener("click", () => {
            const targetId = btn.dataset.clearFor;
            const input = targetId ? document.getElementById(targetId) : null;
            if (!input) {
                return;
            }
            input.value = "";
            updateFileMeta(input);
            setFieldError(input, "");
            if (input === screenshotInput) {
                clearPreview();
            }
            updateSelectedSummary();
            input.focus();
        });
    });

    if (websiteUrlInput) {
        websiteUrlInput.addEventListener("blur", () => {
            if (websiteUrlInput.value.trim()) {
                validateUrlInput();
            }
        });
        websiteUrlInput.addEventListener("input", () => {
            if (websiteUrlInput.getAttribute("aria-invalid") === "true") {
                setFieldError(websiteUrlInput, "");
            }
        });
    }

    [
        [submissionTitleInput, "Submission Title"],
        [submissionNotesInput, "Notes"],
    ].forEach(([field, label]) => {
        if (!field) {
            return;
        }
        field.addEventListener("blur", () => validateMaxLength(field, label));
        field.addEventListener("input", () => {
            if (field.getAttribute("aria-invalid") === "true") {
                setFieldError(field, "");
            }
        });
    });

    // Reset handler cleans up previews, chips, and errors.
    if (uploadForm) {
        uploadForm.addEventListener("reset", () => {
            setTimeout(() => {
                fileInputs.forEach((input) => {
                    updateFileMeta(input);
                    setFieldError(input, "");
                });
                [submissionTitleInput, websiteUrlInput, submissionNotesInput].forEach((field) => {
                    if (field) {
                        setFieldError(field, "");
                    }
                });
                clearPreview();
                if (!keepStatusOnReset) {
                    hideStatus();
                }
                keepStatusOnReset = false;
                updateSelectedSummary();
            }, 0);
        });

        uploadForm.addEventListener("submit", async (event) => {
            event.preventDefault();

            const validationErrors = [];
            let firstInvalidEl = null;

            const titleErr = validateMaxLength(submissionTitleInput, "Submission Title");
            if (titleErr) {
                validationErrors.push(titleErr);
                firstInvalidEl = firstInvalidEl || submissionTitleInput;
            }

            const urlError = validateUrlInput();
            if (urlError) {
                validationErrors.push(urlError);
                firstInvalidEl = firstInvalidEl || websiteUrlInput;
            }

            const notesErr = validateMaxLength(submissionNotesInput, "Notes");
            if (notesErr) {
                validationErrors.push(notesErr);
                firstInvalidEl = firstInvalidEl || submissionNotesInput;
            }

            let totalBytes = 0;
            let fileCount = 0;
            fileInputs.forEach((input) => {
                const file = input.files?.[0];
                if (file) {
                    fileCount += 1;
                    totalBytes += file.size;
                }
                const err = validateFileInput(input);
                if (err) {
                    validationErrors.push(err);
                    firstInvalidEl = firstInvalidEl || input;
                }
            });

            const maxRequestBytes = Number(uploadForm.dataset.maxRequestBytes || 0);
            const maxRequestLabel = uploadForm.dataset.maxRequestLabel || formatBytes(maxRequestBytes);
            if (maxRequestBytes > 0 && totalBytes > maxRequestBytes) {
                validationErrors.push(
                    `Combined file size (${formatBytes(totalBytes)}) exceeds the ${maxRequestLabel} request limit.`
                );
            }

            const hasUrl = Boolean(websiteUrlInput && websiteUrlInput.value.trim());
            if (fileCount === 0 && !hasUrl && validationErrors.length === 0) {
                validationErrors.push(
                    "Please enter a website URL or select at least one supported file (screenshot, HTML, CSS, or JSON)."
                );
                firstInvalidEl = websiteUrlInput || fileInputs[0];
            }

            if (validationErrors.length > 0) {
                showStatus("error", "Please fix the following before submitting:", validationErrors);
                if (firstInvalidEl) {
                    firstInvalidEl.focus();
                } else {
                    uploadStatus?.focus();
                }
                return;
            }

            const formData = new FormData(uploadForm);
            const originalLabel = uploadBtn ? uploadBtn.textContent : "Submit for Review";
            if (uploadBtn) {
                uploadBtn.disabled = true;
                uploadBtn.textContent = "Submitting...";
            }
            showStatus("info", "Validating and storing submission securely...", []);

            try {
                const response = await fetch(uploadForm.action, {
                    method: "POST",
                    body: formData,
                    headers: {
                        "X-Requested-With": "XMLHttpRequest",
                        "X-CSRF-Token": getCsrfToken(),
                        Accept: "application/json",
                    },
                    credentials: "same-origin",
                });

                const payload = await response.json().catch(() => null);
                if (!response.ok || !payload?.ok) {
                    const fieldErrors = payload?.field_errors || {};
                    let focusTarget = null;
                    Object.entries(fieldErrors).forEach(([fieldName, msg]) => {
                        const fieldEl = uploadForm.elements.namedItem(fieldName);
                        if (fieldEl instanceof HTMLElement) {
                            setFieldError(fieldEl, msg);
                            focusTarget = focusTarget || fieldEl;
                        }
                    });
                    const errorList = Array.isArray(payload?.errors) && payload.errors.length > 0
                        ? payload.errors
                        : [payload?.message || `Submission failed (HTTP ${response.status}).`];
                    showStatus("error", payload?.message || "Submission failed.", errorList);
                    if (focusTarget) {
                        focusTarget.focus();
                    } else {
                        uploadStatus?.focus();
                    }
                    return;
                }

                if (uploadedFilesContainer && payload.batch) {
                    const emptyMsg = document.getElementById("emptyUploadsMessage");
                    if (emptyMsg) {
                        emptyMsg.remove();
                    }
                    uploadedFilesContainer.prepend(buildSubmissionCard(payload.batch));
                }
                updateStatsUI(payload.stats);

                keepStatusOnReset = true;
                uploadForm.reset();
                showStatus("success", payload.message || "Submission saved. Status: Pending review.", []);
                uploadStatus?.focus();
            } catch (_networkErr) {
                showStatus(
                    "error",
                    "Could not reach the server. Please verify the Flask server is running and try again.",
                    []
                );
                uploadStatus?.focus();
            } finally {
                if (uploadBtn) {
                    uploadBtn.disabled = false;
                    uploadBtn.textContent = originalLabel;
                }
            }
        });
    }

    // Event delegation for removing files or deleting submissions.
    if (uploadedFilesContainer) {
        uploadedFilesContainer.addEventListener("submit", async (event) => {
            const form = event.target;
            if (!(form instanceof HTMLFormElement)) {
                return;
            }
            const isDeleteFile = form.classList.contains("delete-file-form");
            const isDeleteBatch = form.classList.contains("delete-batch-form");
            if (!isDeleteFile && !isDeleteBatch) {
                return;
            }

            event.preventDefault();
            const submitBtn = form.querySelector('button[type="submit"]');
            if (submitBtn) {
                submitBtn.disabled = true;
            }

            try {
                const response = await fetch(form.action, {
                    method: "POST",
                    body: new FormData(form),
                    headers: {
                        "X-Requested-With": "XMLHttpRequest",
                        "X-CSRF-Token": getCsrfToken(),
                        Accept: "application/json",
                    },
                    credentials: "same-origin",
                });

                const payload = await response.json().catch(() => null);
                if (!response.ok || !payload?.ok) {
                    showStatus("error", payload?.message || "Could not delete the selected item.", []);
                    if (submitBtn) {
                        submitBtn.disabled = false;
                    }
                    return;
                }

                if (isDeleteBatch) {
                    form.closest(".batch-card")?.remove();
                } else {
                    const row = form.closest(".file-row");
                    const card = form.closest(".batch-card");
                    row?.remove();
                    if (card) {
                        const remainingRows = card.querySelectorAll(".file-row").length;
                        const hasUrl = Boolean(card.querySelector(".batch-url"));
                        if (remainingRows === 0 && !hasUrl) {
                            card.remove();
                        } else if (remainingRows === 0) {
                            card.querySelector(".file-list")?.remove();
                            card.appendChild(
                                el(
                                    "p",
                                    "batch-empty",
                                    "URL-only submission (no files uploaded). Status: Pending review."
                                )
                            );
                        }
                    }
                }

                ensureEmptySubmissionsState();
                updateStatsUI(payload.stats);
                showStatus("success", payload.message || "Item removed.", []);
            } catch (_err) {
                showStatus("error", "Network error while deleting. Please try again.", []);
                if (submitBtn) {
                    submitBtn.disabled = false;
                }
            }
        });
    }

    // Print report button (no inline JS handlers).
    document.querySelectorAll("[data-print-report]").forEach((btn) => {
        btn.addEventListener("click", () => {
            window.print();
        });
    });

    window.addEventListener("pagehide", () => {
        if (previewObjectUrl) {
            URL.revokeObjectURL(previewObjectUrl);
            previewObjectUrl = null;
        }
    });

    fileInputs.forEach((input) => {
        if (input.files?.[0]) {
            updateFileMeta(input);
            if (input === screenshotInput && !validateFileInput(input)) {
                updatePreview(input.files[0]);
            }
        }
    });
    updateSelectedSummary();
})();
