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
