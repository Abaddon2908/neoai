//! Оболочка NeoAI на Tauri 2: запускает вычислительное ядро (NeoAI Core), управляет окном,
//! системным треем, автозапуском и корректным завершением дочерних процессов.

use std::fs::OpenOptions;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, State, WindowEvent};

#[derive(Default)]
struct Backend {
    port: u16,
    token: String,
    ready: bool,
    error: Option<String>,
    child: Option<Child>,
}

struct AppState {
    backend: Arc<Mutex<Backend>>,
    close_to_tray: Arc<AtomicBool>,
}

#[derive(Serialize)]
struct BackendInfo {
    port: u16,
    token: String,
    ready: bool,
    error: Option<String>,
}

#[tauri::command]
fn backend_info(state: State<AppState>) -> BackendInfo {
    let b = state.backend.lock().unwrap();
    BackendInfo { port: b.port, token: b.token.clone(), ready: b.ready, error: b.error.clone() }
}

#[tauri::command]
fn set_close_to_tray(state: State<AppState>, enabled: bool) {
    state.close_to_tray.store(enabled, Ordering::SeqCst);
}

fn data_dir() -> PathBuf {
    if let Ok(d) = std::env::var("NEOAI_DATA_DIR") {
        return PathBuf::from(d);
    }
    #[cfg(windows)]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            return PathBuf::from(local).join("NeoAI");
        }
    }
    let home = std::env::var("HOME").unwrap_or_else(|_| ".".into());
    PathBuf::from(home).join(".local/share/NeoAI")
}

fn free_port(preferred: u16) -> u16 {
    if TcpListener::bind(("127.0.0.1", preferred)).is_ok() {
        return preferred;
    }
    TcpListener::bind(("127.0.0.1", 0)).and_then(|l| l.local_addr()).map(|a| a.port()).unwrap_or(preferred)
}

fn random_token() -> String {
    let mut buf = [0u8; 24];
    getrandom::getrandom(&mut buf).expect("системный генератор случайных чисел недоступен");
    buf.iter().map(|b| format!("{:02x}", b)).collect()
}

/// Команда запуска ядра: собранный neoai-core из ресурсов или Python-модуль в режиме разработки.
fn core_command(resource_dir: Option<&Path>) -> Option<Command> {
    if let Ok(cmd) = std::env::var("NEOAI_CORE_CMD") {
        let mut parts = cmd.split_whitespace();
        let mut c = Command::new(parts.next()?);
        c.args(parts);
        return Some(c);
    }
    if let Some(res) = resource_dir {
        let exe = res.join("core").join(if cfg!(windows) { "neoai-core.exe" } else { "neoai-core" });
        if exe.exists() {
            return Some(Command::new(exe));
        }
        // встроенный Python для Windows: core/python/python.exe + исходники ядра в core/app
        let py = res.join("core").join("python").join(if cfg!(windows) { "python.exe" } else { "bin/python3" });
        if py.exists() {
            let mut c = Command::new(py);
            c.args(["-s", "-m", "neoai"])
                .env("PYTHONPATH", res.join("core").join("app"))
                .env("PYTHONIOENCODING", "utf-8")
                .env("PYTHONDONTWRITEBYTECODE", "1");
            return Some(c);
        }
    }
    // режим разработки: python -m neoai из папки backend
    let backend = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../backend");
    if backend.join("neoai").exists() {
        let py = if cfg!(windows) { "python" } else { "python3" };
        let mut c = Command::new(py);
        c.args(["-m", "neoai"]).current_dir(backend);
        return Some(c);
    }
    None
}

fn spawn_backend(app: &AppHandle, state: Arc<Mutex<Backend>>) {
    let res_dir = app.path().resource_dir().ok();
    let ddir = data_dir();
    let _ = std::fs::create_dir_all(&ddir);
    let port = free_port(17860);
    let token = random_token();
    {
        let mut b = state.lock().unwrap();
        b.port = port;
        b.token = token.clone();
    }
    let Some(mut cmd) = core_command(res_dir.as_deref()) else {
        state.lock().unwrap().error = Some("NeoAI Core не найден в папке установки. Переустановите приложение.".into());
        return;
    };
    let log_path = ddir.join("core.log");
    let log = OpenOptions::new().create(true).write(true).truncate(true).open(&log_path);
    cmd.arg("--port").arg(port.to_string())
        .arg("--token").arg(&token)
        .arg("--data-dir").arg(&ddir)
        .arg("--parent-pid").arg(std::process::id().to_string())
        .stdin(Stdio::null());
    if let Some(res) = &res_dir {
        cmd.arg("--resources").arg(res.join("tools"));
    }
    match log {
        Ok(f) => {
            let f2 = f.try_clone().ok();
            cmd.stdout(Stdio::from(f));
            if let Some(f2) = f2 {
                cmd.stderr(Stdio::from(f2));
            }
        }
        Err(_) => {
            cmd.stdout(Stdio::null()).stderr(Stdio::null());
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    match cmd.spawn() {
        Ok(child) => state.lock().unwrap().child = Some(child),
        Err(e) => {
            state.lock().unwrap().error = Some(format!("NeoAI Core не запустился: {e}"));
            return;
        }
    }
    // ожидание готовности ядра в фоне
    std::thread::spawn(move || {
        let started = Instant::now();
        while started.elapsed() < Duration::from_secs(180) {
            if health_ok(port) {
                state.lock().unwrap().ready = true;
                return;
            }
            {
                let mut b = state.lock().unwrap();
                if let Some(child) = b.child.as_mut() {
                    if let Ok(Some(status)) = child.try_wait() {
                        b.error = Some(format!(
                            "NeoAI Core завершился с кодом {status}. Журнал: {}",
                            log_path.display()
                        ));
                        return;
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(300));
        }
        state.lock().unwrap().error = Some(format!("NeoAI Core не ответил за 3 минуты. Журнал: {}", log_path.display()));
    });
}

fn health_ok(port: u16) -> bool {
    let Ok(mut s) = TcpStream::connect_timeout(&([127, 0, 0, 1], port).into(), Duration::from_millis(500)) else {
        return false;
    };
    let _ = s.set_read_timeout(Some(Duration::from_secs(2)));
    if s.write_all(b"GET /api/health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n").is_err() {
        return false;
    }
    let mut buf = [0u8; 64];
    matches!(s.read(&mut buf), Ok(n) if n >= 12 && &buf[9..12] == b"200")
}

fn stop_backend(state: &Arc<Mutex<Backend>>) {
    if let Some(mut child) = state.lock().unwrap().child.take() {
        let _ = child.kill();
        let _ = child.wait();
    }
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// Значение настройки «сворачивать в трей» из settings.json ядра (до запуска интерфейса).
fn read_close_to_tray() -> bool {
    let path = data_dir().join("settings.json");
    std::fs::read_to_string(path)
        .ok()
        .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
        .and_then(|v| v.get("minimize_to_tray").and_then(|x| x.as_bool()))
        .unwrap_or(true)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let backend = Arc::new(Mutex::new(Backend::default()));
    let close_to_tray = Arc::new(AtomicBool::new(read_close_to_tray()));
    let backend_for_exit = backend.clone();
    let start_minimized = std::env::args().any(|a| a == "--minimized");

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            Some(vec!["--minimized"]),
        ))
        .manage(AppState { backend: backend.clone(), close_to_tray: close_to_tray.clone() })
        .invoke_handler(tauri::generate_handler![backend_info, set_close_to_tray])
        .setup(move |app| {
            spawn_backend(app.handle(), backend.clone());

            let open = MenuItem::with_id(app, "open", "Открыть NeoAI", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Выход", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &quit])?;
            TrayIconBuilder::with_id("main")
                .icon(app.default_window_icon().cloned().expect("нет иконки приложения"))
                .tooltip("NeoAI")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, ev| match ev.id.as_ref() {
                    "open" => show_main(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, ev| {
                    if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = ev {
                        show_main(tray.app_handle());
                    }
                })
                .build(app)?;

            if start_minimized {
                if let Some(w) = app.get_webview_window("main") {
                    let _ = w.hide();
                }
            }
            Ok(())
        })
        .on_window_event(move |window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if close_to_tray.load(Ordering::SeqCst) {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("не удалось запустить NeoAI");

    app.run(move |_app, event| {
        if let RunEvent::Exit = event {
            stop_backend(&backend_for_exit);
        }
    });
}
