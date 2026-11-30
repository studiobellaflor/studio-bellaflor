
import os
from datetime import datetime, date, time
from decimal import Decimal
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import func

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "troque-esta-chave-antes-de-publicar")
db_url = os.environ.get("DATABASE_URL", "sqlite:///bellaflor.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "0") == "1"
db = SQLAlchemy(app)


class Admin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)


class Client(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(140), nullable=False)
    phone = db.Column(db.String(40), default="")
    notes = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Appointment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False)
    service = db.Column(db.String(120), nullable=False)
    starts_at = db.Column(db.DateTime, nullable=False)
    duration = db.Column(db.Integer, default=60)
    price = db.Column(db.Numeric(10, 2), default=0)
    status = db.Column(db.String(20), default="Agendado")
    notes = db.Column(db.Text, default="")
    client = db.relationship("Client", backref="appointments")


class Transaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(10), nullable=False)  # entrada / saida
    description = db.Column(db.String(180), nullable=False)
    category = db.Column(db.String(100), default="Geral")
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    happened_on = db.Column(db.Date, nullable=False, default=date.today)
    payment_method = db.Column(db.String(40), default="Pix")
    appointment_id = db.Column(db.Integer, db.ForeignKey("appointment.id"), nullable=True)


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(140), nullable=False)
    quantity = db.Column(db.Integer, default=0)
    minimum = db.Column(db.Integer, default=1)
    unit = db.Column(db.String(30), default="unidade")
    cost = db.Column(db.Numeric(10, 2), default=0)


class StockExit(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(180), default="Uso no atendimento")
    happened_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    product = db.relationship("Product", backref="stock_exits")


def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if "admin_id" not in session:
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped


@app.template_filter("brl")
def brl(value):
    try:
        return ("R$ {:,.2f}".format(float(value or 0))).replace(",", "X").replace(".", ",").replace("X", ".")
    except (ValueError, TypeError):
        return "R$ 0,00"


@app.context_processor
def inject_now():
    return {"today": date.today()}


@app.route("/setup", methods=["GET", "POST"])
def setup():
    if Admin.query.first():
        return redirect(url_for("login"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if len(username) < 3 or len(password) < 10:
            flash("Use um usuário com pelo menos 3 caracteres e senha com pelo menos 10.")
        else:
            db.session.add(Admin(username=username, password_hash=generate_password_hash(password)))
            db.session.commit()
            flash("Administrador criado. Entre com seus dados.")
            return redirect(url_for("login"))
    return render_template("setup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        admin = Admin.query.filter_by(username=request.form.get("username", "").strip()).first()
        if admin and check_password_hash(admin.password_hash, request.form.get("password", "")):
            session.clear()
            session["admin_id"] = admin.id
            return redirect(url_for("dashboard"))
        flash("Usuário ou senha incorretos.")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def dashboard():
    month_start = date.today().replace(day=1)
    income = db.session.query(func.coalesce(func.sum(Transaction.amount), 0)).filter(
        Transaction.kind == "entrada",
        Transaction.happened_on >= month_start
    ).scalar()
    expenses = db.session.query(func.coalesce(func.sum(Transaction.amount), 0)).filter(
        Transaction.kind == "saida",
        Transaction.happened_on >= month_start
    ).scalar()
    appointments = Appointment.query.filter(
        db.func.date(Appointment.starts_at) == date.today()
    ).order_by(Appointment.starts_at).all()
    upcoming = Appointment.query.filter(
        Appointment.starts_at >= datetime.now()
    ).order_by(Appointment.starts_at).limit(5).all()
    clients_count = Client.query.count()
    return render_template(
        "dashboard.html",
        income=income,
        expenses=expenses,
        profit=income - expenses,
        appointments=appointments,
        upcoming=upcoming,
        clients_count=clients_count
    )


@app.route("/agenda", methods=["GET", "POST"])
@login_required
def agenda():
    if request.method == "POST":
        client_id = request.form.get("client_id", type=int)
        starts = datetime.strptime(request.form["starts_at"], "%Y-%m-%dT%H:%M")
        duration = request.form.get("duration", type=int) or 60
        price = Decimal(request.form.get("price", "0").replace(",", "."))

        from datetime import timedelta
        end = starts + timedelta(minutes=duration)
        overlaps = Appointment.query.filter(
            Appointment.status != "Cancelado",
            Appointment.starts_at < end
        ).all()

        if any(a.starts_at + timedelta(minutes=a.duration) > starts for a in overlaps):
            flash("Já existe um atendimento nesse intervalo. Escolha outro horário.")
        elif not Client.query.get(client_id):
            flash("Selecione uma cliente válida.")
        else:
            db.session.add(Appointment(
                client_id=client_id,
                service=request.form["service"].strip(),
                starts_at=starts,
                duration=duration,
                price=price,
                notes=request.form.get("notes", "")
            ))
            db.session.commit()
            flash("Agendamento salvo.")
            return redirect(url_for("agenda"))

    selected = request.args.get("date", date.today().isoformat())
    day = date.fromisoformat(selected)
    items = Appointment.query.filter(
        db.func.date(Appointment.starts_at) == day
    ).order_by(Appointment.starts_at).all()

    return render_template(
        "agenda.html",
        items=items,
        clients=Client.query.order_by(Client.name).all(),
        selected=selected
    )


@app.post("/agenda/<int:item_id>/status")
@login_required
def appointment_status(item_id):
    item = Appointment.query.get_or_404(item_id)
    status = request.form.get("status")
    if status in ["Agendado", "Confirmado", "Concluído", "Cancelado"]:
        item.status = status
        db.session.commit()
        flash("Status atualizado.")
    return redirect(url_for("agenda", date=item.starts_at.date().isoformat()))


@app.route("/clientes", methods=["GET", "POST"])
@login_required
def clients():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if name:
            db.session.add(Client(
                name=name,
                phone=request.form.get("phone", "").strip(),
                notes=request.form.get("notes", "").strip()
            ))
            db.session.commit()
            flash("Cliente cadastrada.")
        return redirect(url_for("clients"))

    return render_template(
        "clients.html",
        clients=Client.query.order_by(Client.name).all()
    )


@app.route("/financeiro", methods=["GET", "POST"])
@login_required
def finance():
    if request.method == "POST":
        amount = Decimal(request.form.get("amount", "0").replace(",", "."))
        if amount <= 0:
            flash("Informe um valor maior que zero.")
        else:
            db.session.add(Transaction(
                kind=request.form["kind"],
                description=request.form["description"].strip(),
                category=request.form.get("category", "Geral"),
                amount=amount,
                happened_on=date.fromisoformat(request.form["happened_on"]),
                payment_method=request.form.get("payment_method", "Pix")
            ))
            db.session.commit()
            flash("Lançamento financeiro registrado.")
            return redirect(url_for("finance"))

    month = request.args.get("month", date.today().strftime("%Y-%m"))
    start = date.fromisoformat(month + "-01")
    end = date(start.year + (start.month == 12), (start.month % 12) + 1, 1)

    rows = Transaction.query.filter(
        Transaction.happened_on >= start,
        Transaction.happened_on < end
    ).order_by(Transaction.happened_on.desc(), Transaction.id.desc()).all()

    total_in = sum((r.amount for r in rows if r.kind == "entrada"), Decimal("0"))
    total_out = sum((r.amount for r in rows if r.kind == "saida"), Decimal("0"))

    return render_template(
        "finance.html",
        rows=rows,
        month=month,
        total_in=total_in,
        total_out=total_out
    )


@app.route("/estoque", methods=["GET", "POST"])
@login_required
def stock():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        quantity = request.form.get("quantity", type=int)
        minimum = request.form.get("minimum", type=int)

        try:
            cost = Decimal(request.form.get("cost", "0").replace(",", "."))
        except Exception:
            cost = Decimal("0")

        if not name or quantity is None or quantity < 0 or minimum is None or minimum < 0 or cost < 0:
            flash("Confira os dados do produto. Quantidades e custos não podem ser negativos.")
        else:
            db.session.add(Product(
                name=name,
                quantity=quantity,
                minimum=minimum,
                unit=request.form.get("unit", "unidade").strip() or "unidade",
                cost=cost
            ))
            db.session.commit()
            flash("Produto cadastrado.")
            return redirect(url_for("stock"))

    products = Product.query.order_by(Product.name).all()
    exits = StockExit.query.order_by(
        StockExit.happened_at.desc(),
        StockExit.id.desc()
    ).limit(100).all()

    return render_template("stock.html", products=products, exits=exits)


@app.post("/estoque/<int:product_id>/adjust")
@login_required
def adjust_stock(product_id):
    product = Product.query.get_or_404(product_id)
    delta = request.form.get("delta", type=int)

    if delta is None or delta == 0:
        flash("Informe uma quantidade válida para ajustar.")
    elif product.quantity + delta < 0:
        flash("A quantidade não pode ficar negativa.")
    else:
        product.quantity += delta
        db.session.commit()
        flash("Estoque atualizado.")

    return redirect(url_for("stock"))


@app.post("/estoque/<int:product_id>/exit")
@login_required
def stock_exit(product_id):
    product = Product.query.get_or_404(product_id)
    quantity = request.form.get("quantity", type=int)
    reason = request.form.get("reason", "").strip() or "Uso no atendimento"

    if quantity is None or quantity <= 0:
        flash("Informe uma quantidade maior que zero para dar baixa.")
    elif quantity > product.quantity:
        flash("A baixa não pode ser maior que a quantidade disponível.")
    else:
        product.quantity -= quantity
        db.session.add(StockExit(
            product_id=product.id,
            quantity=quantity,
            reason=reason
        ))
        db.session.commit()
        flash(f"Baixa registrada: {quantity} {product.unit} de {product.name}.")

    return redirect(url_for("stock"))


@app.post("/estoque/<int:product_id>/empty")
@login_required
def stock_empty(product_id):
    product = Product.query.get_or_404(product_id)

    if product.quantity <= 0:
        flash("Este produto já está com estoque zerado.")
    else:
        quantity = product.quantity
        product.quantity = 0
        db.session.add(StockExit(
            product_id=product.id,
            quantity=quantity,
            reason="Produto acabou"
        ))
        db.session.commit()
        flash(f"{product.name}: estoque zerado e saída registrada no histórico.")

    return redirect(url_for("stock"))


@app.route("/relatorios")
@login_required
def reports():
    rows = Transaction.query.order_by(
        Transaction.happened_on.desc()
    ).limit(200).all()
    return render_template("reports.html", rows=rows)


with app.app_context():
    db.create_all()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
