-- ==============================================================================
-- CASA DA FOTO STUDIO - SCHEMA MYSQL
-- Módulo 1 & 2: Gestão de Clientes, Álbuns (Multi-Galeria) e Fotos
-- ==============================================================================

CREATE DATABASE IF NOT EXISTS casadafoto_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE casadafoto_db;

-- 1. TABELA DE CLIENTES
CREATE TABLE IF NOT EXISTS clients (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(150) NOT NULL,
  phone VARCHAR(50),
  email VARCHAR(255),
  access_token VARCHAR(64) NOT NULL UNIQUE,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_clients_access_token (access_token)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. TABELA DE ÁLBUNS / ENSAIOS (MULTI-GALERIA)
CREATE TABLE IF NOT EXISTS albums (
  id INT AUTO_INCREMENT PRIMARY KEY,
  client_id INT NOT NULL,
  title VARCHAR(255) NOT NULL,
  cover_image_url TEXT,
  event_date DATE,
  status ENUM('em_selecao', 'concluido') NOT NULL DEFAULT 'em_selecao',
  max_photos_included INT NOT NULL DEFAULT 20,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE,
  INDEX idx_albums_client_id (client_id),
  INDEX idx_albums_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. TABELA DE FOTOS
CREATE TABLE IF NOT EXISTS photos (
  id INT AUTO_INCREMENT PRIMARY KEY,
  album_id INT NOT NULL,
  original_name VARCHAR(255) NOT NULL,
  storage_key VARCHAR(255) NOT NULL,
  thumb_url TEXT NOT NULL,
  preview_url TEXT NOT NULL,
  is_selected BOOLEAN NOT NULL DEFAULT FALSE,
  display_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (album_id) REFERENCES albums(id) ON DELETE CASCADE,
  INDEX idx_photos_album_order (album_id, display_order, id),
  INDEX idx_photos_album_selected (album_id, is_selected)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
