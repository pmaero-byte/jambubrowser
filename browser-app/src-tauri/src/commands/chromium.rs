//! Tauri IPC commands for browser operations.
//!
//! These commands are callable from the React frontend via `invoke()`.
//! They delegate to the shared `ChromiumManager` held in app state.

use crate::AppState;
use crate::chromium::audit::AuditReport;
use crate::chromium::downloads::{self, Download};
use crate::chromium::extensions::Extension;
use crate::chromium::tab::TabInfo;
use serde_json::Value;
use std::collections::HashMap;
use std::sync::Mutex;
use tauri::ipc::Channel;
use tauri::State;

/// Registry of in-flight screencast streams, so a tab's stream can be
/// aborted when it ends, errors, or the user leaves the tab.
#[derive(Default)]
pub struct ScreencastRegistry(pub Mutex<HashMap<String, tauri::async_runtime::JoinHandle<()>>>);

/// One message on a live-view screencast.
#[derive(Clone, serde::Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ScreencastEvent {
    /// Base64 JPEG frame.
    Frame { data: String },
    /// Stream failed; `message` is user-presentable.
    Error { message: String },
    /// Stream ended (tab closed, navigation, or abort).
    End,
}

/// Start a live-view screencast for a tab. Frames flow through `on_frame`
/// at up to ~30–60 FPS until `browser_stop_screencast` or the tab closes.
#[tauri::command]
pub async fn browser_start_screencast(
    tab_id: String,
    quality: Option<i32>,
    max_width: Option<i32>,
    on_frame: Channel<ScreencastEvent>,
    state: State<'_, AppState>,
    registry: State<'_, ScreencastRegistry>,
) -> Result<(), String> {
    let ws_url = {
        let mgr = state.chromium.lock().await;
        let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
        mgr.tab_ws_url(&tab_id)
            .ok_or_else(|| format!("Tab not found: {tab_id}"))?
    };

    // Replace any existing stream for this tab.
    if let Some(existing) = registry.0.lock().unwrap().remove(&tab_id) {
        existing.abort();
    }

    let frames = on_frame.clone();
    let handle = tauri::async_runtime::spawn(async move {
        let result = crate::chromium::cdp::run_screencast(
            &ws_url,
            quality.unwrap_or(70),
            max_width.unwrap_or(1280),
            0,
            1,
            |data| {
                let _ = frames.send(ScreencastEvent::Frame { data });
            },
        )
        .await;
        if let Err(message) = result {
            let _ = on_frame.send(ScreencastEvent::Error { message });
        }
        let _ = on_frame.send(ScreencastEvent::End);
    });
    registry.0.lock().unwrap().insert(tab_id, handle);
    Ok(())
}

/// Stop a tab's live-view screencast.
#[tauri::command]
pub async fn browser_stop_screencast(
    tab_id: String,
    registry: State<'_, ScreencastRegistry>,
) -> Result<(), String> {
    if let Some(handle) = registry.0.lock().unwrap().remove(&tab_id) {
        handle.abort();
    }
    Ok(())
}

// ── Commands ─────────────────────────────────────────────────────

/// Create a new tab and navigate to `url`. Returns tab info.
#[tauri::command]
pub async fn browser_new_tab(
    url: String,
    state: State<'_, AppState>,
) -> Result<TabInfo, String> {
    let mut mgr = state.chromium.lock().await;
    let mgr = mgr
        .as_mut()
        .ok_or("Browser engine not initialized")?;
    mgr.create_tab(&url).await
}

/// Navigate an existing tab to a new URL.
#[tauri::command]
pub async fn browser_navigate(
    tab_id: String,
    url: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.navigate(&tab_id, &url).await
}

/// Reload the current page in a tab.
#[tauri::command]
pub async fn browser_reload(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.reload(&tab_id).await
}

/// Go back in a tab's history.
#[tauri::command]
pub async fn browser_go_back(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.go_back(&tab_id).await
}

/// Go forward in a tab's history.
#[tauri::command]
pub async fn browser_go_forward(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.go_forward(&tab_id).await
}

/// Close a tab.
#[tauri::command]
pub async fn browser_close_tab(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mut mgr = state.chromium.lock().await;
    let mgr = mgr
        .as_mut()
        .ok_or("Browser engine not initialized")?;
    mgr.close_tab(&tab_id).await
}

/// Capture a screenshot of a tab (returns base64 PNG data URL).
#[tauri::command]
pub async fn browser_capture_screenshot(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    let b64 = mgr.capture_screenshot(&tab_id).await?;
    Ok(format!("data:image/png;base64,{b64}"))
}

/// Execute JavaScript in a tab and return the result.
#[tauri::command]
pub async fn browser_evaluate(
    tab_id: String,
    expression: String,
    state: State<'_, AppState>,
) -> Result<String, String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.evaluate(&tab_id, &expression).await
}

/// Forward a mouse event to the page in a tab.
///
/// Coordinates are CSS pixels in the page's viewport — the frontend
/// translates from the scaled screenshot before invoking this.
#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub async fn browser_mouse_event(
    tab_id: String,
    event_type: String,
    x: f64,
    y: f64,
    button: String,
    click_count: i32,
    delta_x: f64,
    delta_y: f64,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.dispatch_mouse_event(&tab_id, &event_type, x, y, &button, click_count, delta_x, delta_y)
        .await
}

/// Forward a keyboard event to the page in a tab.
///
/// `event_type` is `rawKeyDown` / `keyUp` / `char`; `text` is set for
/// `char` events; `modifiers` is the CDP bitmask (Alt=1, Ctrl=2, Meta=4,
/// Shift=8).
#[tauri::command]
pub async fn browser_key_event(
    tab_id: String,
    event_type: String,
    key: String,
    code: String,
    text: Option<String>,
    windows_virtual_key_code: Option<i32>,
    modifiers: i32,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.dispatch_key_event(
        &tab_id,
        &event_type,
        &key,
        &code,
        text.as_deref(),
        windows_virtual_key_code,
        modifiers,
    )
    .await
}

/// Insert text into the page's focused editable element (Input.insertText).
#[tauri::command]
pub async fn browser_type_text(
    tab_id: String,
    text: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.insert_text(&tab_id, &text).await
}

/// List all open tabs.
#[tauri::command]
pub async fn browser_list_tabs(
    state: State<'_, AppState>,
) -> Result<Vec<TabInfo>, String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    Ok(mgr.list_tabs())
}

/// Get the current URL and title of a tab.
#[tauri::command]
pub async fn browser_get_tab_info(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<TabInfo, String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.get_tab(&tab_id)
        .ok_or_else(|| format!("Tab not found: {tab_id}"))
}

/// Get all cookies for a tab.
#[tauri::command]
pub async fn browser_get_cookies(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.get_cookies(&tab_id).await
}

/// Clear all cookies for a tab.
#[tauri::command]
pub async fn browser_clear_cookies(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.clear_cookies(&tab_id).await
}

/// Delete a specific cookie from a tab.
#[tauri::command]
pub async fn browser_delete_cookie(
    tab_id: String,
    name: String,
    domain: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.delete_cookie(&tab_id, &name, &domain).await
}

/// List all discovered browser extensions.
#[tauri::command]
pub async fn browser_list_extensions(
    state: State<'_, AppState>,
) -> Result<Vec<Extension>, String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    Ok(mgr.list_extensions())
}

/// Enable or disable an extension. Persisted to browser-settings.json;
/// takes effect on the next browser (re)launch because Chrome can only
/// load/unload unpacked extensions at startup. Call `browser_restart`
/// to apply immediately.
#[tauri::command]
pub async fn browser_set_extension_enabled(
    id: String,
    enabled: bool,
) -> Result<(), String> {
    crate::chromium::settings::set_extension_enabled(&id, enabled)?;
    Ok(())
}

/// Read the persisted browser settings (extension states, profile mode).
#[tauri::command]
pub async fn browser_get_settings() -> Result<crate::chromium::settings::BrowserSettings, String> {
    Ok(crate::chromium::settings::load())
}

/// Opt in/out of a persistent Chrome profile (cookies and logins survive
/// restarts). Default off = fresh ephemeral profile wiped on exit.
/// Takes effect on the next browser (re)launch; call `browser_restart`
/// to apply immediately.
#[tauri::command]
pub async fn browser_set_persistent_profile(enabled: bool) -> Result<(), String> {
    crate::chromium::settings::set_persistent_profile(enabled)?;
    Ok(())
}

/// Restart the Chromium engine now, re-reading persisted settings.
/// Used by the UI's "Restart browser now" action after changing
/// extension or profile settings. Same code path as the crash watchdog.
#[tauri::command]
pub async fn browser_restart(state: State<'_, AppState>) -> Result<(), String> {
    let mut mgr = state.chromium.lock().await;
    let mgr = mgr.as_mut().ok_or("Browser engine not initialized")?;
    mgr.restart().await
}

/// Run a page audit on the active tab (perf, a11y, SEO, security).
#[tauri::command]
pub async fn browser_run_audit(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<AuditReport, String> {
    let mgr = state.chromium.lock().await;
    let mgr = mgr.as_ref().ok_or("Browser engine not initialized")?;
    mgr.run_audit(&tab_id).await
}

/// Sync a tab's metadata (title + URL) from the live page.
#[tauri::command]
pub async fn browser_sync_tab(
    tab_id: String,
    state: State<'_, AppState>,
) -> Result<TabInfo, String> {
    let mut mgr = state.chromium.lock().await;
    let mgr = mgr
        .as_mut()
        .ok_or("Browser engine not initialized")?;
    mgr.sync_tab(&tab_id).await
}

/// Toggle ad/tracker blocking on a tab.
#[tauri::command]
pub async fn browser_set_adblock(
    tab_id: String,
    enabled: bool,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mut mgr = state.chromium.lock().await;
    let mgr = mgr
        .as_mut()
        .ok_or("Browser engine not initialized")?;
    mgr.set_adblock_enabled(&tab_id, enabled).await
}

/// Toggle fingerprint protection on a tab.
#[tauri::command]
pub async fn browser_set_fingerprint(
    tab_id: String,
    enabled: bool,
    state: State<'_, AppState>,
) -> Result<(), String> {
    let mut mgr = state.chromium.lock().await;
    let mgr = mgr
        .as_mut()
        .ok_or("Browser engine not initialized")?;
    mgr.set_fingerprint_enabled(&tab_id, enabled).await
}

/// List all files in the download directory, newest first.
#[tauri::command]
pub async fn browser_list_downloads() -> Result<Vec<Download>, String> {
    let dir = downloads::default_download_dir();
    Ok(downloads::scan_downloads(&dir))
}

/// Open a downloaded file with the OS default handler.
#[tauri::command]
pub async fn browser_open_download(path: String) -> Result<(), String> {
    downloads::open_download(&path)
}

/// Remove a downloaded file from the download directory.
#[tauri::command]
pub async fn browser_remove_download(path: String) -> Result<(), String> {
    downloads::remove_download(&path)
}

/// Fetch a URL server-side and save it to the download directory.
/// Returns the absolute path of the saved file. Used by the PDF
/// "Download" button to get the file onto disk for a native reader.
#[tauri::command]
pub async fn browser_download_url(url: String) -> Result<String, String> {
    downloads::download_url_to_dir(&url).await
}

// ── Segmented HTTP downloads (torrent-style pieces over HTTP) ──────

/// Start a segmented HTTP download: the file is split into parallel
/// byte-range pieces (like torrent pieces) and fetched concurrently.
/// `connections` is 1–16 (default 8); small files use a single stream.
#[tauri::command]
pub async fn browser_http_start(
    url: String,
    connections: Option<usize>,
    manager: State<'_, std::sync::Arc<crate::chromium::download_manager::DownloadManager>>,
) -> Result<crate::chromium::download_manager::TransferInfo, String> {
    // Stash the Arc globally so `resume` can re-drive tasks after the
    // worker exits (Tauri State gives &Arc, we need Arc for spawn).
    crate::chromium::download_manager::set_global_manager(manager.inner().clone());
    manager.inner().start_http(url, connections).await
}

/// Live list of segmented HTTP transfers with progress/speed/ETA.
#[tauri::command]
pub async fn browser_http_list(
    manager: State<'_, std::sync::Arc<crate::chromium::download_manager::DownloadManager>>,
) -> Result<Vec<crate::chromium::download_manager::TransferInfo>, String> {
    Ok(manager.inner().list().await)
}

#[tauri::command]
pub async fn browser_http_pause(
    id: String,
    manager: State<'_, std::sync::Arc<crate::chromium::download_manager::DownloadManager>>,
) -> Result<crate::chromium::download_manager::TransferInfo, String> {
    manager.inner().pause(&id).await
}

#[tauri::command]
pub async fn browser_http_resume(
    id: String,
    manager: State<'_, std::sync::Arc<crate::chromium::download_manager::DownloadManager>>,
) -> Result<crate::chromium::download_manager::TransferInfo, String> {
    crate::chromium::download_manager::set_global_manager(manager.inner().clone());
    manager.inner().resume(&id).await
}

#[tauri::command]
pub async fn browser_http_cancel(
    id: String,
    manager: State<'_, std::sync::Arc<crate::chromium::download_manager::DownloadManager>>,
) -> Result<crate::chromium::download_manager::TransferInfo, String> {
    manager.inner().cancel(&id).await
}

#[tauri::command]
pub async fn browser_http_remove(
    id: String,
    delete_file: Option<bool>,
    manager: State<'_, std::sync::Arc<crate::chromium::download_manager::DownloadManager>>,
) -> Result<(), String> {
    manager.inner().remove(&id, delete_file.unwrap_or(false)).await
}

// ── BitTorrent downloads (magnet / .torrent) ────────────────────────

/// Add a torrent by magnet link, `.torrent` URL, or local `.torrent` path.
#[tauri::command]
pub async fn browser_torrent_add(
    input: String,
    only_files: Option<Vec<usize>>,
    manager: State<'_, std::sync::Arc<crate::chromium::torrent::TorrentManager>>,
) -> Result<crate::chromium::torrent::TorrentInfo, String> {
    manager.inner().add(input, only_files).await
}

/// Add a `.torrent` file from base64 bytes (frontend file picker).
#[tauri::command]
pub async fn browser_torrent_add_bytes(
    base64_bytes: String,
    manager: State<'_, std::sync::Arc<crate::chromium::torrent::TorrentManager>>,
) -> Result<crate::chromium::torrent::TorrentInfo, String> {
    use base64::Engine;
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(base64_bytes.trim())
        .map_err(|e| format!("bad base64 .torrent: {e}"))?;
    manager.inner().add_bytes(bytes).await
}

#[tauri::command]
pub async fn browser_torrent_list(
    manager: State<'_, std::sync::Arc<crate::chromium::torrent::TorrentManager>>,
) -> Result<Vec<crate::chromium::torrent::TorrentInfo>, String> {
    Ok(manager.inner().list().await)
}

#[tauri::command]
pub async fn browser_torrent_pause(
    id: String,
    manager: State<'_, std::sync::Arc<crate::chromium::torrent::TorrentManager>>,
) -> Result<crate::chromium::torrent::TorrentInfo, String> {
    manager.inner().pause(&id).await
}

#[tauri::command]
pub async fn browser_torrent_resume(
    id: String,
    manager: State<'_, std::sync::Arc<crate::chromium::torrent::TorrentManager>>,
) -> Result<crate::chromium::torrent::TorrentInfo, String> {
    manager.inner().resume(&id).await
}

#[tauri::command]
pub async fn browser_torrent_remove(
    id: String,
    delete_files: Option<bool>,
    manager: State<'_, std::sync::Arc<crate::chromium::torrent::TorrentManager>>,
) -> Result<(), String> {
    manager.inner().remove(&id, delete_files.unwrap_or(false)).await
}

/// Look up a vault credential for a URL. Proxies the Python backend's
/// /vault/credential/full endpoint over localhost. The backend handles
/// URL validation, vault unlock, password decryption, and access logging.
///
/// Returns Ok(None) when the vault is locked, no credential exists, or
/// the backend is unreachable. The frontend renders these as the same
/// "no saved login" state to avoid leaking vault details.
#[tauri::command]
pub async fn vault_get_credential(
    url: String,
    state: State<'_, AppState>,
) -> Result<Option<serde_json::Value>, String> {
    let backend = state.backend_url.clone();
    let endpoint = format!("{backend}/vault/credential/full?url={}", urlencode(&url));
    let token = std::env::var("JAMBU_VAULT_REVEAL_TOKEN").ok();
    let client = reqwest::Client::new();
    let mut request = client.get(&endpoint);
    if let Some(token) = token.as_deref() {
        if !token.is_empty() {
            request = request.header("X-Jambu-Vault-Token", token);
        }
    }
    match request.send().await {
        Ok(resp) if resp.status().is_success() => {
            let cred: serde_json::Value = resp
                .json()
                .await
                .map_err(|e| format!("vault parse: {e}"))?;
            Ok(Some(cred))
        }
        Ok(resp) if resp.status().as_u16() == 404 => Ok(None),
        Ok(resp) if resp.status().as_u16() == 403 => Err(
            "vault credential reveal is disabled; set JAMBU_VAULT_REVEAL_TOKEN".to_string(),
        ),
        Ok(resp) => Err(format!("vault http {}", resp.status())),
        Err(e) => Err(format!("vault unreachable: {e}")),
    }
}

fn urlencode(s: &str) -> String {
    // Minimal percent-encoding for the query string. We only need to
    // escape the chars that the URL parser treats specially — same
    // approach as chromium/downloads.rs.
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => {
                out.push(b as char);
            }
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}
