import os
import secrets
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.middleware.proxy_fix import ProxyFix

load_dotenv()

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = 'auth.login'
login_manager.login_message_category = 'warning'
csrf = CSRFProtect()


def normalize_database_url(database_url):
    if database_url.startswith('postgres://'):
        return database_url.replace('postgres://', 'postgresql+psycopg://', 1)
    if database_url.startswith('postgresql://'):
        return database_url.replace('postgresql://', 'postgresql+psycopg://', 1)
    return database_url


def can_connect_database(database_url):
    connect_args = (
        {'connect_timeout': 5}
        if database_url.startswith(('postgresql://', 'postgresql+psycopg://'))
        else None
    )
    engine = create_engine(database_url, connect_args=connect_args) if connect_args else create_engine(database_url)
    try:
        with engine.connect() as connection:
            connection.execute(text('SELECT 1'))
        return True
    except SQLAlchemyError:
        return False
    finally:
        engine.dispose()


def create_app(test_config=None):
    app = Flask(
        __name__,
        instance_relative_config=True,
        template_folder='../templates',
        static_folder='../static',
    )
    environment = os.getenv('APP_ENV', 'development').strip().lower()
    secret_key = os.getenv('SECRET_KEY')
    if environment == 'production' and not secret_key:
        raise RuntimeError('Set a strong SECRET_KEY before starting in production.')
    if environment == 'production' and len(secret_key) < 32:
        raise RuntimeError('Production SECRET_KEY must contain at least 32 characters.')

    configured_database_url = normalize_database_url(
        os.getenv('DATABASE_URL', 'sqlite:///food_expiry.db')
    )
    database_url = configured_database_url
    database_fallback_used = False
    if (
        environment == 'production'
        and configured_database_url.startswith(('postgresql+psycopg://', 'postgresql://'))
        and not can_connect_database(configured_database_url)
    ):
        database_url = 'sqlite:///food_expiry.db'
        database_fallback_used = True

    app.config.from_mapping(
        SECRET_KEY=secret_key or secrets.token_urlsafe(32),
        SQLALCHEMY_DATABASE_URI=database_url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        UPLOAD_FOLDER='data/uploads',
        MAX_CONTENT_LENGTH=12 * 1024 * 1024,
        WTF_CSRF_TIME_LIMIT=3600,
        REMEMBER_COOKIE_DURATION=timedelta(days=30),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SAMESITE='Lax',
    )
    if test_config:
        app.config.update(test_config)

    if environment == 'production':
        app.config.update(
            SESSION_COOKIE_SECURE=True,
            REMEMBER_COOKIE_SECURE=True,
            PREFERRED_URL_SCHEME='https',
        )
        proxy_count = int(os.getenv('TRUSTED_PROXY_COUNT', '1'))
        if proxy_count:
            app.wsgi_app = ProxyFix(
                app.wsgi_app,
                x_for=proxy_count,
                x_proto=proxy_count,
                x_host=proxy_count,
            )

        @app.after_request
        def add_hsts_header(response):
            response.headers['Strict-Transport-Security'] = 'max-age=31536000'
            return response

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    if database_fallback_used:
        app.logger.warning(
            'The configured PostgreSQL database is unavailable; '
            'using SQLite fallback storage. Inventory and accounts may be lost '
            'when the Render web service restarts.'
        )

    from .models import User, Product, AlertSettings
    with app.app_context():
        db.create_all()
        user_columns = {column['name'] for column in inspect(db.engine).get_columns('users')}
        if 'avatar' not in user_columns:
            with db.engine.begin() as connection:
                connection.execute(text(
                    "ALTER TABLE users ADD COLUMN avatar VARCHAR(16) NOT NULL DEFAULT '👩‍🍳'"
                ))

    from .routes import auth_bp, main_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)

    return app
