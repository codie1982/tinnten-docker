# Tinnten test ortamı · Faz 1.1

`plan.json` test gruplarını, bağımlılıklarını ve temel profilin ayarlarını belirler.
`baseline.json` sunucudaki 14 kayıtlı konteynerin yerel imaj kimliklerini ve
sıralı Compose dosyalarının özetlerini sabitler. İmaj kimliği registry manifest
özeti veya kaynak kod commit'i anlamına gelmez.

## Kontrol

Yerel birim testleri Python 3.10+ kullanır ve Docker'a bağlanmaz.

```sh
python3 -B -m unittest discover -s test-stack
```

Aşağıdaki komutlar yalnız test sunucusunda, repo kökünden çalıştırılır.
Sunucu kontrolünde Python 3.12 ve Compose 2.37 kullanıldı.

```sh
python3 -B test-stack/preview.py --group api
python3 -B test-stack/preview.py --group core --group api --group v20-chat --group mcp --group v20-tasks
```

| Grup | Seçim |
|---|---|
| core | PostgreSQL, Redis, RabbitMQ, Elasticsearch, Storage, Mailpit ve Keycloak |
| api | tinnten-server, Keycloak, PostgreSQL, RabbitMQ ve Redis |
| v20-chat | Memory, Outbox ve Outbox imajından türetilen Turn adayı |
| v20-tasks | Cron kaydını denetler. Cron ve Assistant Task Worker beklemede kalır |
| mcp | Control API, Runtime, Web ve tanımlı temel bağımlılıkları |

Grup seçimi zorunludur. Komut yalnız inceleme yapar. Her servis için
`tinnten-test` konteyner etiketindeki dosya sırasını kullanır. İlk dosya
`/root/tinnten-test/compose.json` olmalıdır. Çözümlenen test tanımı ve
konteyner kaydı karşılaştırılır. `assemble` seçili servislerin yeni Compose
modelini bellekte üretir. İkinci Compose kontrolü bu modeli standart girdiden
okur. Sır değerleri ve model diske veya terminale yazılmaz. Kaynak dizindeki
üretim Compose dosyası bu işleme katılmaz.

## Kayıtlı durumdan farklar

- API'nin kayıtlı bağımlılık etiketi boş. Modelde Keycloak, RabbitMQ ve Redis
  korunur. MCP'de kayıtlı iki dahili embedding adresi korunur.
- API ve V20'de pilotun özel bağlantısı ve kodlama ayarları çıkarılır.
  Kodlama, otomatik kampanya, görev, video ve diğer arka plan işleyicileri
  kapalıdır. Kimlik doğrulama ve Memory iş listesi korunur.
- Otomatik yeniden başlatma ve imaj çekme kapalıdır. Kalıcı diskler var olan
  test disklerine başvurur. Yayımlanan portlar yalnız geri döngü adresini kullanır.
- Turn için henüz bağımsız konteyner kaydı yok. Çalıştırma dosyasının varlığı
  işleyicinin kuyruk tüketmeye hazır olduğunu kanıtlamaz.

## Sınırlar ve geri dönüş

Önizleme dağıtım yapmaz. Eski konteynerler, imajlar, dosyalar ve diskler yerinde
kalır. Mevcut önizlemeyi yeniden üretmek için bu Git sürümüyle aynı kayıtlar
gerekir. Kayıtlar silinirse özetlerden dosyalar geri üretilemez. İlk dağıtımdan
önce servis başına sıralı dosya listesini, dosyaları, bağlanan kaynakları ve
imajları sunucuda erişimi kısıtlı yedekte koruyun. Eski pilotu otomatik açmayın.

MongoDB hedefi ve yetkileri, dış erişim, embedding hedefleri, test posta ve
ödeme yönlendirmesi, MCP yayın adresi ve eski kuyruklar Faz 1.2'de
doğrulanmalıdır. Başarılı önizleme servis sağlığı veya çalışma izni vermez.

## Faz 1.2 ve 1.3 · Yeni izole ortam

Eski `tinnten-test` kayıtlarında ağ, Mongo ve kodlama pilotu uygun değil.
Bu dizindeki `preview.py` eski durumun karşılaştırmasıdır. Yeni ortam
`lab.py` üzerinden ayrı oluşturulur. Eski Compose kaynaklarından yalnızca
kilitli imaj kimlikleri kullanılır. Ortam değişkenleri, kuyruklar, dosya
bağlantıları, kimlik bilgileri ve diskler aktarılmaz.

**Geçici veri.** Yeni MongoDB, PostgreSQL, RabbitMQ, Redis, Elasticsearch ve
nesne deposu yalnız bellek tabanlı geçici dosya sistemleri kullanır. Bir veri
servisini durdurmak onun test verisini kaybettirir. `/run/tinnten-isolated-test`
altındaki özel test bilgileri makine yeniden başladığında kaybolur.
Bu profil kalıcı kayıt veya yedekleme için kullanılmaz. Eski test verilerine,
üretim verilerine ve boşta duran Mongo diskine ihtiyaç duymaz.

### Kurulum ve doğrulama

Yalnız test sunucusunda Python 3.12 ve Docker 28.3 ile uygulandı. Bu komutlar
kullanıcının bilgisayarında çalıştırılmaz. İmaj kimlikleri makinede bulunmalı.
MCP uygulama ve Web imajları Builder `c0311a3ef93037765bdc16f499e3eaa2f6c3ed2c`
sürümünün `deploy/Dockerfile` dosyasındaki `app` ve `web-hosted` hedeflerinden
üretildi. Kaynak commit'i `org.opencontainers.image.revision` etiketinde bulunur.
İmajlar yeniden derlenirse yeni kimlikleri incelemeden kilidi değiştirmeyin.

| Komut | Etki |
|---|---|
| `python3 -B test-stack/isolation.py` | Eski ortamı yalnız Docker kayıtlarından karşılaştırır |
| `python3 -B test-stack/lab.py init` | Boş kurulumda sahiplik kaydı, kapalı ağ, Mongo replica set ve üç ayrı kullanıcı oluşturur |
| `python3 -B test-stack/lab.py resume` | Yalnız replica set kurulduktan sonra yarım kalan hesap oluşturmayı sürdürür |
| `python3 -B test-stack/lab.py core` | Üç hesapla rol ve geri alma kontrolünden sonra yedi altyapı servisini oluşturur |
| `python3 -B test-stack/api.py` | Keycloak test alanını, sentetik hesabı ve sınırlı dizin okuyucusunu hazırlar, API açar |
| `python3 -B test-stack/mcp.py` | Yalnız staging ortamında hosted Control API, Runtime ve Web oluşturur |
| `python3 -B test-stack/chat.py --start` | Yeni veritabanında üç iş koleksiyonu boşsa V20 tüketicilerini açar |
| `python3 -B test-stack/accept.py` | Test hesabıyla oturum açar. Port, yetki, WebSocket, Mailpit ve MCP kontrollerini yapar |
| `python3 -B test-stack/chat.py` | V20 işlemlerini, komutlarını ve ortamı doğrular. Mesaj göndermez |
| `python3 -B test-stack/mcp_smoke.py` | Ağsız, geçici Mongo ve ayrı test süreciyle yayın ve geri alma testleri yapar |

Kurulum komutları var olan konteynerleri değiştirmez. İlk Keycloak açılışı ve
MCP'nin hazırlığı zaman alabilir. Bağımlılıklar hazırlanırken başlatma
reddedilirse yeni servis oluşturmadan önce durumunu kontrol edin.
Çalışan sistemde yalnız doğrulama komutları gereklidir. Veritabanı testleri
özel test kaydını aynı işlem içinde geri alır. Giriş denemesi bir test
oturumu oluşturur. Varsayılan başlangıçta cron, görev tüketicisi, kodlama,
ödeme kimlik bilgileri, abonelik ve kampanya tüketicileri yoktur.

### Erişim ve durdurma

`tinnten-isolated-test-net` iç ağında IPv4 ağ geçidi kapalıdır.
Konteynerler port yayımlamaz. `access.py` sabit hedeflere, yalnız
`127.0.0.1` üzerindeki 15001, 18080, 18025, 18095 ve 19000 portlarından
gelen bağlantıları aktarır. Her bağlantı doğrulanmış API konteynerinde
yetkisiz kullanıcıyla açılır. Kullanıcının bilgisayarında `npm run dev:test`
SSH tünelini ve Next.js'i başlatır. Yalnız erişimi kapatmak için sunucuda
`systemctl stop tinnten-isolated-test-access` kullanılabilir. Bu geçici
systemd birimidir. Test ağına ikinci ağ veya dış DNS geçidi eklenmez.

Kısmi geri dönüşte yalnız yeni ve etiketi doğrulanmış uygulama süreçlerini
durdurun. Veri servislerini, volume'ları ve eski Compose projesini koruyun.
Erişim katmanı API kimliğini başlangıçta sabitler. API yeniden oluşturulursa
erişim katmanını yeniden doğrulayın. Sunucu veya veri servislerinin yeniden
başlatılmasıyla kalıcılık testi bu geçici profilde kapsam dışıdır.

### V20 zamanlanmış görev kabulü

Yalnız izole test sunucusunda, boş bir geçici dizinde çalıştırın. Doğrulanmış
Git arşivlerinden bu deponun `test-stack/` dizinini, API deposunu `server/`
ve cron deposunu `cron/` altına çıkarın. API için `src`, `contracts`,
`workflow-engine/src`, `workflow-engine/package.json`, `package.json` ve
`tests/integration/assistant-tasks` gereklidir. Cron için `config`, `controller`,
`helpers`, `middleware`, `models`, `services`, `workers`, `tests` ve `package.json` kullanın. Bağımlılık dizinlerini ve ortam
dosyalarını taşımayın. `python3 -B test-stack/tasks.py` mevcut laboratuvarı
doğrular, her çalıştırmada ayrı bir dahili ağ, geçici Keycloak, Mongo ve
Redis oluşturur. Host portu veya kalıcı veri dizini kullanmaz.

Yalnız iki yeni görev kimliği tüketilir. Cron profilinin giriş noktası
`tests/managedTaskProfile.mjs` dosyasıdır. Genel cron başlangıcı, abonelikler,
kampanyalar ve kodlama kapalı kalır. Kullanıcı bağlamı ve model yanıtı
test verisinden gelir. Servis kimliği, HTTP teslimi ve sonuç bildirimi
gerçek servis kodunu kullanır. Normal API ve sohbet tüketicilerinin görev
ayarları değişmez. Başarı ve hata yolları yalnız bu çalıştırmanın kaynaklarını kaldırır.
