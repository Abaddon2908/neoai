// Скрывает консольное окно в релизной сборке Windows
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    neoai_lib::run()
}
