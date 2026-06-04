"""
Модели данных под реальные выгрузки ОАТИ.

Главная сущность — Violation (нарушение). Объект контроля, балансодержатель
и т.п. — поля внутри. Это даёт максимальную гибкость импорта и работы с
разнородными выгрузками без миграций.
"""
from datetime import datetime, date

from sqlalchemy import (
    String, Integer, Float, Date, DateTime, ForeignKey, Text, Index, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class District(Base):
    """Округ Москвы. Полигон — JSON-строка [[lon, lat], ...]."""
    __tablename__ = "districts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    full_name: Mapped[str] = mapped_column(String(255))
    polygon_json: Mapped[str] = mapped_column(Text)


class Raion(Base):
    """Район Москвы (внутри округа). Точные полигоны из OSM."""
    __tablename__ = "raions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    osm_id: Mapped[str | None] = mapped_column(String(50), nullable=True, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    district_id: Mapped[int | None] = mapped_column(
        ForeignKey("districts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    polygon_json: Mapped[str] = mapped_column(Text)


class Violation(Base):
    """
    Нарушение (запись из выгрузки ОАТИ).

    Одна строка выгрузки = одно нарушение. Соответствует структуре файла
    "Пример выгрузки ОАТИ" с 42 колонками.
    """
    __tablename__ = "violations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # === Идентификация ===
    violation_number: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)  # Номер нарушения
    cafap_number: Mapped[str | None] = mapped_column(String(50), nullable=True)                  # Номер ЦАФАП
    technical_id: Mapped[str | None] = mapped_column(String(50), nullable=True, unique=True)     # Техническое поле (id)

    # === Что произошло ===
    survey_result: Mapped[str | None] = mapped_column(String(100), nullable=True)                # Результат обследования
    violation_name_ekn: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)  # Наименование по ЕКН
    violation_name_other: Mapped[str | None] = mapped_column(String(500), nullable=True)         # Наименование не ЕКН
    violation_kind: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)   # Вид нарушения (устранимое/неустранимое)
    violation_type: Mapped[str | None] = mapped_column(String(50), nullable=True)                # Тип нарушения (простое/грубое)
    criticality: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)       # Критичность (Да/Нет)
    koap_article: Mapped[str | None] = mapped_column(String(50), nullable=True)                  # Статья КоАП
    additional_feature: Mapped[str | None] = mapped_column(String(255), nullable=True)           # Доп. признак нарушения
    by_camera_eczcd: Mapped[str | None] = mapped_column(String(10), nullable=True)               # Через камеры ГИС ЕЦХД

    # === Статус и сроки ===
    status: Mapped[str] = mapped_column(String(100), index=True)                                 # Статус нарушения
    survey_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)    # Дата обследования
    fix_deadline: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)           # Срок устранения
    control_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)                   # Контрольный срок устранения
    last_control_date: Mapped[date | None] = mapped_column(Date, nullable=True)                  # Дата последнего контроля ОАТИ
    last_fix_mark_date: Mapped[date | None] = mapped_column(Date, nullable=True)                 # Дата последней отметки об устранении
    control_count: Mapped[int | None] = mapped_column(Integer, nullable=True)                    # Кол-во контролей устранения

    # === Кто и где ===
    department: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)       # Структурное подразделение
    responsible_person: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True) # ФИО ответственного
    object_name: Mapped[str | None] = mapped_column(String(500), nullable=True)                  # Наименование объекта
    object_kind: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)      # Вид объекта (ВК_*)
    object_element: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)   # Элемент объекта
    address: Mapped[str | None] = mapped_column(String(500), nullable=True)                      # Адрес
    raion: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)            # Район
    okrug_text: Mapped[str | None] = mapped_column(String(255), nullable=True)                   # Округ (как в файле)
    object_external_id: Mapped[str | None] = mapped_column(String(50), nullable=True)            # ID объекта
    unom: Mapped[str | None] = mapped_column(String(50), nullable=True)                          # UNOM
    balance_holder: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)   # Балансодержатель
    customer: Mapped[str | None] = mapped_column(String(500), nullable=True)                     # Заказчик
    contractor: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)       # Подрядчик
    grbs: Mapped[str | None] = mapped_column(String(500), nullable=True)                         # ГРБС
    data_source: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)      # Источник данных

    # === Геопозиция (может быть NULL если в выгрузке нет GPS) ===
    lat: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    district_id: Mapped[int | None] = mapped_column(
        ForeignKey("districts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    district: Mapped["District | None"] = relationship("District")

    # === Тексты ===
    violator_comment: Mapped[str | None] = mapped_column(Text, nullable=True)                    # Комментарий нарушителя
    report_text: Mapped[str | None] = mapped_column(Text, nullable=True)                         # Рапорт
    description: Mapped[str | None] = mapped_column(Text, nullable=True)                         # Описание нарушения
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)                             # Комментарий

    # === Фото-URL (внешние, на pknd.mos.ru) ===
    photo_violation_url: Mapped[str | None] = mapped_column(String(500), nullable=True)          # Фото нарушения
    photo_fix_url: Mapped[str | None] = mapped_column(String(500), nullable=True)                # Фото нарушителя об устранении
    photo_control_url: Mapped[str | None] = mapped_column(String(500), nullable=True)            # Фото контроля устранения

    # === Производный normalized-статус для удобства фильтра карты ===
    # ok / warn / violation / critical / pending / closed
    norm_status: Mapped[str] = mapped_column(String(20), index=True, default="violation")

    # === Пространственные агрегаты (вычисляются при импорте) ===
    h3_8: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)   # ~460м
    h3_9: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)   # ~170м
    h3_10: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)  # ~65м
    inferred_cluster_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    street_norm: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    raion_id: Mapped[int | None] = mapped_column(
        ForeignKey("raions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    raion_ref: Mapped["Raion | None"] = relationship("Raion")

    # === Мультитенантность (личные кабинеты) ===
    # Владелец нарушения — пользователь который его загрузил.
    # Все запросы фильтруются по owner_id, данные изолированы между кабинетами.
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # === Системное ===
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        Index("idx_violations_okrug_status", "raion", "status"),
        Index("idx_violations_kind_dept", "object_kind", "department"),
    )


class User(Base):
    """
    Пользователь системы.

    Роли:
      - admin: может всё (импорт, удаление, управление пользователями)
      - user: только просмотр + базовые операции

    district_id (опционально) — для будущего ACL по округам:
      если задан, пользователь видит только нарушения этого округа.
      None = доступ ко всем (используется для admin или городских координаторов).
    """
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)

    # bcrypt hash, никогда не хранится в plaintext
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    # 'admin' | 'user'
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="user", index=True)

    # ACL: если задан district_id — пользователь видит только этот округ
    district_id: Mapped[int | None] = mapped_column(
        ForeignKey("districts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    district: Mapped["District | None"] = relationship("District")

    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Snapshot(Base):
    """
    Снепшот дашборда — застывшие данные на момент создания.

    Используется для шеринга по публичной ссылке: получатель видит
    данные какими они были когда снепшот создавался, даже если потом
    исходные данные изменились или удалились.

    payload_json — весь агрегированный результат (KPI, виджеты, точки карты).
    Рендерится на клиенте без обращения к живой БД.
    """
    __tablename__ = "snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Публичный токен в URL — случайный, не угадывается
    token: Mapped[str] = mapped_column(String(48), unique=True, index=True, nullable=False)

    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Замороженные данные дашборда (JSON-строка)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    # Описание применённых фильтров (для отображения "снепшот по ВАО за май")
    filters_summary: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Кто создал
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Срок действия (NULL = бессрочно)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Можно отозвать не удаляя
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    # Счётчик просмотров
    view_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class AuditLog(Base):
    """
    Журнал аудита — кто, когда, какое действие совершил.

    Для госструктуры это требование: фиксируем вход, импорт, удаление,
    создание/отзыв снепшотов, изменение пользователей.

    Не пишем сюда чтения (GET) — только изменяющие действия,
    иначе журнал захлебнётся.
    """
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Кто (может быть NULL если действие анонимное или юзер удалён)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Что: машиночитаемый код действия (login, import_file, delete_all, ...)
    action: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    # Человекочитаемое описание
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Доп. детали в JSON (например количество импортированных строк)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Результат: success / failure
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="success")

    # Откуда (IP клиента)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class Photo(Base):
    """
    Локально загруженные фото к нарушению.
    Внешние URL-фото (с pknd.mos.ru) хранятся прямо в Violation в полях photo_*_url.
    Этот класс — для фото, которые пользователь сам загружает с диска.
    """
    __tablename__ = "photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    violation_id: Mapped[int] = mapped_column(
        ForeignKey("violations.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    original_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    category: Mapped[str | None] = mapped_column(String(50), nullable=True)  # violation/fix/control
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class UserLayer(Base):
    """
    Пользовательский гео-слой: набор полигонов или точек, загруженный
    пользователем (GeoJSON или CSV с координатами). Хранится в его кабинете.

    Примеры: «Слой: парковые территории», «Мои зоны контроля».
    geometry_type — 'polygon' | 'point' (для отрисовки и анализа вхождения).
    geojson_data — FeatureCollection в виде JSON-строки.
    feature_count — число объектов (для отображения в списке без парсинга).
    """
    __tablename__ = "user_layers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    geometry_type: Mapped[str] = mapped_column(String(20), default="polygon", nullable=False)
    geojson_data: Mapped[str] = mapped_column(Text, nullable=False)
    feature_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Цвет слоя на карте (hex) — пользователь может задать свой
    color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Виден ли слой по умолчанию
    is_visible: Mapped[bool] = mapped_column(default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
