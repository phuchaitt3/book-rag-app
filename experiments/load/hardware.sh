# Sourced by answers.sh and uploads.sh: the hardware and the settings in force, read live.
hardware() {
  date -Is; docker info --format '{{.NCPU}} CPUs, {{.MemTotal}} bytes for Docker'
  nvidia-smi --query-gpu=name,clocks.max.graphics,clocks.gr,power.limit --format=csv
  python ~/claude-config/scripts/gpu_run.py cap status || true
  powershell -NoProfile -Command "(Get-CimInstance Win32_Processor | Select-Object Name,MaxClockSpeed,CurrentClockSpeed | Out-String).Trim()"
  echo "processor cap on mains (hex percent):$(powercfg //query SCHEME_CURRENT SUB_PROCESSOR PROCTHROTTLEMAX | grep 'AC Power' | cut -d: -f2)"
  echo "mains power: $(powershell -NoProfile -Command '(Get-CimInstance -Namespace root/wmi BatteryStatus).PowerOnline')"
  docker exec bookrag-load-ollama-1 ollama ps
  docker logs bookrag-load-ollama-1 2>&1 | grep -o 'OLLAMA_NUM_PARALLEL:[0-9]*\|OLLAMA_MAX_QUEUE:[0-9]*' | sort -u
}
