from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    department: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(200), unique=True)
    password: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(20))  # requester | developer | admin
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    requested_srs = relationship(
        "ServiceRequest",
        back_populates="requester",
        foreign_keys="ServiceRequest.requester_id",
    )
    assigned_srs = relationship(
        "ServiceRequest",
        back_populates="assignee",
        foreign_keys="ServiceRequest.assignee_id",
    )
    logs = relationship("RequestLog", back_populates="actor")


class ServiceRequest(Base):
    __tablename__ = "service_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    department: Mapped[str | None] = mapped_column(String(100))
    request_type: Mapped[str] = mapped_column(String(30))   # 시스템개발 | 데이터보정 | 데이터추출
    priority: Mapped[str] = mapped_column(String(20))        # 긴급 | 높음 | 보통 | 낮음
    hoped_completion_date: Mapped[date | None] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default="registered")
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolution_content: Mapped[str | None] = mapped_column(Text)
    resolved_date: Mapped[date | None] = mapped_column(Date)
    processing_effort: Mapped[float | None] = mapped_column(Float)  # 처리공수 (man-day)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    requester = relationship("User", back_populates="requested_srs", foreign_keys=[requester_id])
    assignee = relationship("User", back_populates="assigned_srs", foreign_keys=[assignee_id])
    logs = relationship("RequestLog", back_populates="service_request", order_by="RequestLog.created_at")


class RequestLog(Base):
    __tablename__ = "request_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    service_request_id: Mapped[int] = mapped_column(ForeignKey("service_requests.id"))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(30))  # created | status_change | assign | memo
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str | None] = mapped_column(String(30))
    from_assignee_id: Mapped[int | None] = mapped_column(Integer)
    to_assignee_id: Mapped[int | None] = mapped_column(Integer)
    memo: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    service_request = relationship("ServiceRequest", back_populates="logs")
    actor = relationship("User", back_populates="logs", foreign_keys=[actor_id])
