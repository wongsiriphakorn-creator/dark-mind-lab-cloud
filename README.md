# รหัสจิตวิทยา - Dark Mind Lab (24/7 Cloud Auto Video Factory)

ระบบผลิตและโพสต์คลิปจิตวิทยาด้านมืดความยาว 5 นาทีแบบอัตโนมัติ 100% บนคลาวด์ (ไม่ต้องเปิดคอมพิวเตอร์)

## ตารางทำงานอัตโนมัติทุกวัน (เวลาประเทศไทย UTC+7)
- **รอบเที่ยง:** เริ่มผลิต `11:45 น.` → โพสต์ลง **YouTube** + **Facebook Page** ช่วง `~11:50–12:00 น.`
- **รอบเย็น:** เริ่มผลิต `17:45 น.` → โพสต์ลง **YouTube** + **Facebook Page** ช่วง `~17:50–18:00 น.`

## GitHub Actions Secrets ที่ต้องตั้งค่า (Settings → Secrets and variables → Actions)
1. `GEMINI_API_KEY` — Gemini API Key สำหรับเขียนสคริปต์ + พากย์เสียงสตูดิโอ (`th-th-storyteller-1`)
2. `ZAPIER_WEBHOOK_URL` — ลิงก์ Catch Hook ของ Zap Workflow (`Dark Mind Lab — Cloud Auto Publisher`)

> **หมายเหตุสำคัญเรื่องการส่งไฟล์:**
> หากตั้ง Repository เป็น **Public** ระบบจะใช้ GitHub Actions **ฟรีไม่จำกัดนาที** และส่งไฟล์วิดีโอชั่วคราวเข้า Zapier ได้ทันทีแล้วลบทิ้งใน 105 วินาที (Secrets ทั้งหมดถูกเข้ารหัสปลอดภัย มองไม่เห็นจากภายนอก)
> หากตั้ง Repository เป็น **Private** ให้สร้าง Public Staging Repo เปล่า 1 อันแล้วใส่เพิ่มอีก 2 Secrets คือ `STAGING_REPO` (`username/repo`) และ `STAGING_TOKEN`
