r"""分发打包契约测试：Docker 镜像配置、Windows Inno Setup 脚本与 Release 工作流。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_docker_files_exist_and_follow_security_contracts():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    entrypoint = (ROOT / "tools" / "docker-entrypoint.sh").read_text(encoding="utf-8")

    assert "python:3.12-slim" in dockerfile
    assert "httpx" in dockerfile and "python-docx" in dockerfile
    assert "websockets" not in dockerfile
    assert "EXPOSE 8765" in dockerfile
    assert "/api/health" in dockerfile
    assert "rm -f /app/app/.env" in dockerfile

    assert "./data:/app/data" in compose
    assert ":8765" in compose

    assert "app/.env" in dockerignore
    assert "data/memory" in dockerignore
    assert "data/config" in dockerignore

    assert "--host 0.0.0.0" in entrypoint
    assert "--no-open" in entrypoint


def test_windows_installer_script_uses_user_install_and_excludes_secrets():
    iss = (ROOT / "installer" / "veyra.iss").read_text(encoding="utf-8")
    builder = (ROOT / "tools" / "build-installer.ps1").read_text(encoding="utf-8")

    assert "{localappdata}\\Veyra" in iss
    assert "PrivilegesRequired=lowest" in iss
    assert "Veyra.exe" in iss

    assert '".env"' in builder
    assert '"tests"' in builder
    assert "Compress-Archive" in builder
    assert "installer\\veyra.iss" in builder


def test_release_workflow_gates_on_check_and_smokes_docker():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "python tools/check.py" in workflow
    assert "tools/build-installer.ps1" in workflow
    assert "docker build" in workflow
    assert "/api/health" in workflow


def test_release_workflow_builds_android_apk():
    """手机端 APK 由 CI 统一出包并挂到 Release（普通用户不再自己装 Android SDK）。"""
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

    assert "android-apk:" in workflow
    assert "ubuntu-latest" in workflow
    assert "mobile/package-lock.json" in workflow
    assert "npx cap sync android" in workflow

    # 版本号：dispatch 输入 → tag 名去 v → mobile/version.json 的 versionName
    assert "github.event.inputs.version" in workflow
    assert 'REF_NAME#v' in workflow
    assert "mobile/version.json" in workflow
    assert "-PveyraVersionCode=" in workflow
    assert "-PveyraVersionName=" in workflow

    assert "mobile/android/app/build/outputs/apk/debug/app-debug.apk" in workflow
    assert "dist/Veyra-${VER}-android.apk" in workflow

    assert "veyra-android-apk" in workflow
    assert "dist/Veyra-*-android.apk" in workflow
    assert "startsWith(github.ref, 'refs/tags/v')" in workflow
    assert "softprops/action-gh-release@v2" in workflow

    # 打 tag 前必须 bump versionCode，否则装过旧包的手机会认不出新版本
    assert "fetch-depth: 0" in workflow
    assert "Check versionCode is newer than the previous tag" in workflow
    assert "--sort=-v:refname" in workflow


def test_gitignore_excludes_dist_build_output():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "dist/" in gitignore.splitlines()
