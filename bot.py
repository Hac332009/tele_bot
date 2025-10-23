import logging
import os
import json
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
import yt_dlp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, 
    CallbackQueryHandler, ContextTypes, filters
)
from telegram.constants import ChatAction
from urllib.parse import urlparse
import aiohttp
import aiofiles

# إعدادات السجل
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# المتغيرات الثابتة
USERS_FILE = 'users_data.json'
DOWNLOADS_DIR = 'downloads'
SHARE_REQUIREMENT = 3
FREE_USES_AFTER_SHARE = 5
MAX_FILE_SIZE = 2000 * 1024 * 1024  # 2GB بالبايت

# التأكد من وجود مجلد التحميلات
Path(DOWNLOADS_DIR).mkdir(exist_ok=True)

class UserManager:
    """إدارة بيانات المستخدمين"""
    
    def __init__(self, file_path=USERS_FILE):
        self.file_path = file_path
        self.users = self.load_users()
    
    def load_users(self):
        """تحميل بيانات المستخدمين"""
        if os.path.exists(self.file_path):
            try:
                with open(self.file_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except:
                return {}
        return {}
    
    def save_users(self):
        """حفظ بيانات المستخدمين"""
        try:
            with open(self.file_path, 'w', encoding='utf-8') as f:
                json.dump(self.users, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"خطأ في حفظ بيانات المستخدمين: {e}")
    
    def get_user(self, user_id):
        """الحصول على بيانات المستخدم"""
        user_id_str = str(user_id)
        if user_id_str not in self.users:
            self.users[user_id_str] = {
                'audio_extractions': 0,
                'shared_count': 0,
                'shares': [],
                'creation_date': datetime.now().isoformat(),
                'last_reset': datetime.now().isoformat()
            }
            self.save_users()
        return self.users[user_id_str]
    
    def can_extract_audio(self, user_id):
        """التحقق من إمكانية استخراج الصوت"""
        user = self.get_user(user_id)
        
        # التحقق من انتهاء صلاحية المشاركات
        self.check_and_reset_shares(user_id)
        
        # المحاولة الأولى مجانية
        if user['audio_extractions'] == 0:
            return True, "الاستخراج الأول مجاني"
        
        # بعد الاستخراج الأول، يحتاج إلى 3 مشاركات
        if user['shared_count'] >= SHARE_REQUIREMENT:
            user['audio_extractions'] = 0
            user['shared_count'] = 0
            user['shares'] = []
            user['last_reset'] = datetime.now().isoformat()
            self.save_users()
            return True, f"شكراً! وصلت إلى {SHARE_REQUIREMENT} مشاركات. حصلت على {FREE_USES_AFTER_SHARE} محاولات جديدة"
        
        remaining = SHARE_REQUIREMENT - user['shared_count']
        return False, f"شارك الرابط مع {remaining} أشخاص آخرين لفتح الميزة ({user['shared_count']}/{SHARE_REQUIREMENT})"
    
    def check_and_reset_shares(self, user_id):
        """التحقق من انتهاء صلاحية المشاركات"""
        user = self.get_user(user_id)
        try:
            last_reset = datetime.fromisoformat(user['last_reset'])
            
            if datetime.now() - last_reset > timedelta(days=30):
                user['audio_extractions'] = 0
                user['shared_count'] = 0
                user['shares'] = []
                user['last_reset'] = datetime.now().isoformat()
                self.save_users()
        except Exception as e:
            logger.error(f"خطأ في التحقق من صلاحية المشاركات: {e}")
    
    def record_extraction(self, user_id):
        """تسجيل استخراج صوت"""
        user = self.get_user(user_id)
        user['audio_extractions'] += 1
        self.save_users()
    
    def record_share(self, user_id, shared_user_id):
        """تسجيل مشاركة"""
        user = self.get_user(user_id)
        
        if shared_user_id not in user['shares']:
            user['shares'].append(shared_user_id)
            user['shared_count'] += 1
            self.save_users()
            return True
        return False

# مدير المستخدمين
user_manager = UserManager()

class VideoDownloader:
    """فئة تحميل الفيديوهات"""
    
    @staticmethod
    def is_valid_url(url):
        """التحقق من صحة الرابط"""
        try:
            result = urlparse(url)
            return all([result.scheme in ['http', 'https'], result.netloc])
        except:
            return False
    
    @staticmethod
    async def get_video_info_async(url):
        """الحصول على معلومات الفيديو بشكل غير متزامن"""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, VideoDownloader.get_video_info, url)
    
    @staticmethod
    def get_video_info(url):
        """الحصول على معلومات الفيديو"""
        try:
            ydl_opts = {
                'quiet': True,
                'no_warnings': True,
                'socket_timeout': 15,
                'extract_flat': False,
                'force_ipv4': True,
                'http_headers': {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.5',
                    'Accept-Encoding': 'gzip, deflate',
                    'DNT': '1',
                    'Connection': 'keep-alive',
                    'Upgrade-Insecure-Requests': '1',
                },
                'proxy': '',  # يمكن إضافة بروكسي هنا إذا لزم الأمر
            }
            
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                
                formats = info.get('formats', [])
                video_formats = []
                audio_formats = []
                
                for fmt in formats:
                    vcodec = fmt.get('vcodec', 'none')
                    acodec = fmt.get('acodec', 'none')
                    filesize = fmt.get('filesize', 0)
                    
                    # تخطي التنسيقات كبيرة الحجم جداً
                    if filesize and filesize > MAX_FILE_SIZE:
                        continue
                    
                    if vcodec != 'none' and acodec != 'none':
                        quality = fmt.get('format_note', f"{fmt.get('height', 'N/A')}p")
                        if not quality or quality == 'none':
                            quality = f"{fmt.get('height', 'N/A')}p"
                        
                        video_formats.append({
                            'format_id': fmt['format_id'],
                            'quality': quality,
                            'filesize': filesize,
                            'fps': fmt.get('fps', 0),
                            'ext': fmt.get('ext', 'mp4')
                        })
                    
                    if acodec != 'none' and vcodec == 'none':
                        audio_formats.append({
                            'format_id': fmt['format_id'],
                            'abr': fmt.get('abr', 0),
                            'acodec': acodec,
                            'ext': fmt.get('ext', 'm4a'),
                            'filesize': filesize
                        })
                
                # إذا لم نجد تنسيقات صوتية، نبحث عن أي تنسيق به صوت
                if not audio_formats:
                    for fmt in formats:
                        if fmt.get('acodec', 'none') != 'none':
                            audio_formats.append({
                                'format_id': fmt['format_id'],
                                'abr': fmt.get('abr', 128),
                                'acodec': fmt.get('acodec', 'mp4a'),
                                'ext': fmt.get('ext', 'm4a'),
                                'filesize': fmt.get('filesize', 0)
                            })
                            break
                
                return {
                    'title': info.get('title', 'فيديو'),
                    'duration': info.get('duration', 0),
                    'thumbnail': info.get('thumbnail', ''),
                    'webpage_url': info.get('webpage_url', url),
                    'video_formats': sorted(video_formats, key=lambda x: x.get('filesize', 0) or 0, reverse=True)[:8],
                    'audio_formats': sorted(audio_formats, key=lambda x: x.get('abr', 0) or 0, reverse=True)[:5]
                }
        except Exception as e:
            logger.error(f"خطأ في الحصول على معلومات الفيديو: {str(e)}")
            return None
    
    @staticmethod
    async def download_video_async(url, format_id, output_path):
        """تحميل الفيديو بصيغة محددة بشكل غير متزامن"""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, VideoDownloader.download_video, url, format_id, output_path)
    
    @staticmethod
    def download_video(url, format_id, output_path):
        """تحميل الفيديو بصيغة محددة"""
        try:
            ydl_opts = {
                'format': format_id,
                'outtmpl': output_path,
                'quiet': True,
                'no_warnings': True,
                'socket_timeout': 30,
                'retries': 3,
                'fragment_retries': 3,
                'skip_unavailable_fragments': True,
                'continue_dl': True,
                'http_headers': {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                    'Accept': '*/*',
                    'Accept-Language': 'en-US,en;q=0.5',
                    'Accept-Encoding': 'gzip, deflate',
                    'DNT': '1',
                    'Connection': 'keep-alive',
                },
                'noprogress': True,
            }
            
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            
            return True
        except Exception as e:
            logger.error(f"خطأ في تحميل الفيديو: {str(e)}")
            return False
    
    @staticmethod
    async def extract_audio_async(url, audio_format_id, output_path):
        """استخراج الصوت من الفيديو بشكل غير متزامن"""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, VideoDownloader.extract_audio, url, audio_format_id, output_path)
    
    @staticmethod
    def extract_audio(url, audio_format_id, output_path):
        """استخراج الصوت من الفيديو"""
        try:
            ydl_opts = {
                'format': audio_format_id,
                'postprocessors': [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }],
                'outtmpl': output_path,
                'quiet': True,
                'no_warnings': True,
                'socket_timeout': 30,
                'retries': 3,
                'fragment_retries': 3,
                'skip_unavailable_fragments': True,
                'http_headers': {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                    'Accept': '*/*',
                    'Accept-Language': 'en-US,en;q=0.5',
                    'Accept-Encoding': 'gzip, deflate',
                    'DNT': '1',
                    'Connection': 'keep-alive',
                },
                'noprogress': True,
            }
            
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            
            return True
        except Exception as e:
            logger.error(f"خطأ في استخراج الصوت: {str(e)}")
            return False

# معالجات الأوامر الأساسية
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالج أمر البدء"""
    user = update.effective_user
    user_manager.get_user(user.id)
    
    welcome_text = f"""👋 مرحباً {user.first_name}!
🎬 أنا بوت تحميل الفيديوهات المتقدم
🚀 المميزات:
✅ تحميل من جميع المنصات
✅ اختيار الجودة المفضلة
✅ استخراج الصوت MP3
✅ سرعة عالية جداً
✅ بدون حد أقصى للحجم
📝 كيفية الاستخدام:
أرسل لي رابط فيديو وسأساعدك!"""
    
    keyboard = [[
        InlineKeyboardButton("ℹ️ معلومات", callback_data='info'),
        InlineKeyboardButton("❓ مساعدة", callback_data='help')
    ]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(welcome_text, reply_markup=reply_markup)

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالج أمر المساعدة"""
    help_text = """📚 دليل الاستخدام:
1️⃣ أرسل رابط الفيديو
2️⃣ اختر الجودة المفضلة
3️⃣ انتظر حتى ينتهي التحميل
🎵 استخراج الصوت:
• المحاولة الأولى: مجانية
• الحد الأقصى: 5 مرات بعد كل 3 مشاركات
🔗 الروابط المدعومة:
• YouTube • Facebook • Instagram
• TikTok • Twitter • Dailymotion
• وغيرها من منصات الفيديو
⚡ سرعة التحميل تعتمد على:
• سرعة الإنترنت
• حجم الفيديو
• جودة الفيديو المختارة"""
    await update.message.reply_text(help_text)

async def handle_url(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالج روابط الفيديو"""
    user = update.effective_user
    url = update.message.text.strip()
    
    # التحقق من صحة الرابط
    if not VideoDownloader.is_valid_url(url):
        await update.message.reply_text(
            "❌ الرابط غير صحيح\n"
            "الرجاء إرسال رابط صحيح يبدأ بـ http أو https"
        )
        return
    
    # عرض رسالة التحميل
    status_msg = await update.message.reply_text(
        "⏳ جاري جلب معلومات الفيديو...\n"
        "⚡ هذا قد يستغرق عدة ثوان"
    )
    # الحصول على معلومات الفيديو بشكل غير متزامن
    try:
        video_info = await VideoDownloader.get_video_info_async(url)
    except Exception as e:
        logger.error(f"خطأ في جلب معلومات الفيديو: {str(e)}")
        await status_msg.edit_text(
            "❌ لم أتمكن من جلب معلومات الفيديو\n"
            "تأكد من صحة الرابط وحاول مجدداً"
        )
        return
    
    if not video_info or not video_info.get('video_formats'):
        await status_msg.edit_text(
            "❌ لم أتمكن من جلب معلومات الفيديو\n"
            "تأكد من صحة الرابط وحاول مجدداً"
        )
        return
    
    # حفظ البيانات في السياق
    context.user_data['url'] = url
    context.user_data['video_info'] = video_info
    
    # إنشء لوحة المفاتيح لاختيار الجودة
    keyboard = []
    
    for i, fmt in enumerate(video_info['video_formats'][:5]):
        quality = fmt['quality']
        size_mb = fmt['filesize'] / (1024**2) if fmt['filesize'] else 0
        button_text = f"📹 {quality} ({size_mb:.1f} MB)"
        keyboard.append([InlineKeyboardButton(button_text, callback_data=f"video_{fmt['format_id']}")])
    
    # إضافة خيار الصوت إذا كان متاحاً
    if video_info.get('audio_formats'):
        keyboard.append([InlineKeyboardButton("🎵 الصوت فقط (MP3)", callback_data='audio')])

    keyboard.append([InlineKeyboardButton("❌ إلغاء", callback_data='cancel')])

    reply_markup = InlineKeyboardMarkup(keyboard)
    
    duration_minutes = video_info['duration'] // 60
    duration_seconds = video_info['duration'] % 60
    info_text = (
        f"✅ تم جلب المعلومات بنجاح!\n"
        f"📺 العنوان: {video_info['title'][:50]}...\n"
        f"⏱️ المدة: {duration_minutes}:{duration_seconds:02d} دقيقة\n"
        f"👇 اختر الجودة المفضلة:"
    )
    await status_msg.edit_text(info_text, reply_markup=reply_markup)
    
async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالج نقرات الأزرار"""
    query = update.callback_query
    user = update.effective_user
    await query.answer()
    
    data = query.data

    if data == 'info':
        info_text = (
            "ℹ️ معلومات البوت:\n"
            "🤖 نسخة: 2.0 محسنة\n"
            "⚡ تحميل فائق السرعة\n"
            "📱 متوافق مع جميع الأجهزة\n"
            "🔒 آمن وموثوق\n"
            "🌍 يدعم آلاف المنصات"
        )
        await query.edit_message_text(info_text)
        await help_command(update, context)

    elif data == 'cancel':
        await query.edit_message_text("❌ تم الإلغاء")

    elif data == 'audio':
        # التحقق من إمكانية استخراج الصوت
        can_extract, message = user_manager.can_extract_audio(user.id)
        
        if not can_extract:
            keyboard = [[InlineKeyboardButton("↩️ رجوع", callback_data='back')]]
            await query.edit_message_text(
                f"🔐 ميزة مقفولة\n{message}",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            return
        # بدء تحميل الصوت
        url = context.user_data.get('url')
        video_info = context.user_data.get('video_info')
        
        if not url or not video_info:
            await query.edit_message_text("❌ حدث خطأ. حاول مجدداً")
            return
        await query.edit_message_text(
            "🎵 جاري استخراج الصوت...\n"
            "⏳ الرجاء الانتظار"
        )
        try:
            # اختيار أفضل صيغة صوت
            audio_formats = video_info.get('audio_formats', [])
            if not audio_formats:
                await query.edit_message_text(
                    "❌ لا توجد مسارات صوتية متاحة لهذا الفيديو"
                )
                return
            
            audio_format = audio_formats[0]
            
            timestamp = int(datetime.now().timestamp())
            output_file = os.path.join(
                DOWNLOADS_DIR,
                f"audio_{user.id}_{timestamp}"
            )
            
            success = await VideoDownloader.extract_audio_async(
                url,
                audio_format['format_id'],
                output_file
            )
            
            if success:
                # البحث عن الملف المحفوظ
                audio_files = sorted(
                    Path(DOWNLOADS_DIR).glob(f"audio_{user.id}_{timestamp}*"),
                    key=os.path.getmtime,
                    reverse=True
                )
                
                if audio_files:
                    audio_file = str(audio_files[0])
                    file_size = os.path.getsize(audio_file)
                    
                    if file_size > 50 * 1024 * 1024:  # أكثر من 50MB
                        await query.edit_message_text(
                            f"⚠️ حجم الملف الصوتي كبير جداً ({file_size/1024/1024:.1f} MB)\n"
                            "يتجاوز حد التلجرام للرسائل (50MB)"
                        )
                        os.remove(audio_file)
                        return
                    
                    await context.bot.send_chat_action(
                        chat_id=query.message.chat_id,
                        action=ChatAction.UPLOAD_AUDIO
                    )
                    
                    try:
                        async with aiofiles.open(audio_file, 'rb') as f:
                            await context.bot.send_audio(
                                chat_id=query.message.chat_id,
                                audio=await f.read(),
                                title=video_info['title'][:64],
                                performer="Bot Extraction",
                                caption="✅ تم استخراج الصوت بنجاح!"
                            )
                        
                        # حذف الملف بعد الإرسال
                        os.remove(audio_file)
                        
                        # تسجيل الاستخراج
                        user_manager.record_extraction(user.id)
                        
                        await query.edit_message_text(
                            "✅ تم إرسال الملف بنجاح!\n"
                            "شارك البوت مع أصدقائك للحصول على مزيد من الاستخراجات"
                        )
                    except Exception as e:
                        logger.error(f"خطأ في إرسال الملف: {e}")
                        await query.edit_message_text(
                            "❌ حدث خطأ في إرسال الملف الصوتي\n"
                            "حاول مجدداً"
                        )
                        try:
                            os.remove(audio_file)
                        except:
                            pass
                else:
                    await query.edit_message_text(
                        "❌ لم يتم العثور على الملف المحفوظ"
                    )
            else:
                await query.edit_message_text(
                    "❌ حدث خطأ في استخراج الصوت\n"
                    "حاول مجدداً"
                )
        except Exception as e:
            logger.error(f"خطأ في معالج الصوت: {str(e)}")
            await query.edit_message_text(
                f"❌ حدث خطأ: {str(e)[:100]}\n"
                "الرجاء محاولة رابط آخر"
            )

    elif data.startswith('video_'):
        format_id = data.replace('video_', '')
        
        url = context.user_data.get('url')
        video_info = context.user_data.get('video_info')
        
        if not url or not video_info:
            await query.edit_message_text("❌ حدث خطأ. حاول مجدداً")
            return
        
        await query.edit_message_text(
            "📥 جاري تحميل الفيديو...\n"
            "⏳ هذا قد يستغرق دقائق حسب حجم الفيديو"
        )
        
        try:
            timestamp = int(datetime.now().timestamp())
            output_file = os.path.join(
                DOWNLOADS_DIR,
                f"video_{user.id}_{timestamp}.%(ext)s"
            )
            
            success = await VideoDownloader.download_video_async(url, format_id, output_file)
            
            if success:
                # البحث عن الملف المحفوظ
                video_files = sorted(
                    Path(DOWNLOADS_DIR).glob(f"video_{user.id}_{timestamp}*"),
                    key=os.path.getmtime,
                    reverse=True
                )
                
                if video_files:
                    video_file = str(video_files[0])
                    file_size = os.path.getsize(video_file)
                    await context.bot.send_chat_action(
                        chat_id=query.message.chat_id,
                        action=ChatAction.UPLOAD_VIDEO
                    )
                    
                    if file_size <= 50 * 1024 * 1024:
                        try:
                            with open(video_file, 'rb') as f:
                                await context.bot.send_video(
                                    chat_id=query.message.chat_id,
                                    video=f,
                                    caption="✅ تم تحميل الفيديو بنجاح!",
                                    supports_streaming=True
                                )
                            os.remove(video_file)
                            await query.edit_message_text("✅ تم إرسال الفيديو بنجاح!")
                        except Exception as e:
                            logger.error(f"خطأ في إرسال الفيديو: {e}")
                            await query.edit_message_text(
                                "❌ خطأ في إرسال الفيديو\n"
                                "حاول مجدداً"
                            )
                            try:
                                os.remove(video_file)
                            except:
                                pass
                    else:
                        await query.edit_message_text(
                            f"⚠️ حجم الفيديو {file_size/1024/1024:.1f} MB\n"
                            "يتجاوز حد التلجرام للرسائل (50MB)\n"
                            "جرب اختيار جودة أقل"
                        )
                        try:
                            os.remove(video_file)
                        except:
                            pass
                else:
                    await query.edit_message_text(
                        "❌ لم يتم العثور على الملف المحفوظ"
                    )
            else:
                await query.edit_message_text(
                    "❌ حدث خطأ في تحميل الفيديو\n"
                    "حاول مجدداً أو جرب جودة أخرى"
                )
        except Exception as e:
            logger.error(f"خطأ في معالج الفيديو: {str(e)}")
            await query.edit_message_text(
                f"❌ حدث خطأ: {str(e)[:100]}\n"
                "الرجاء محاولة رابط آخر أو جودة أخرى"
            )

    elif data == 'back':
        # العودة إلى القائمة السابقة
        url = context.user_data.get('url')
        if url:
            await handle_url(update, context)

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالج الأخطاء"""
    logger.error(f"خطأ: {context.error}")
    
    if update and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "❌ حدث خطأ غير متوقع\n"
                "حاول مجدداً أو استخدم /start"
            )
        except:
            pass

def main():
    """الدالة الرئيسية"""
    # ضع توكن البوت هنا أو استخدم متغير بيئة
    BOT_TOKEN = os.environ.get("BOT_TOKEN", "8412594170:AAGw4J4qSxxDD0AbOFJ-Uz8uuJkv9xa-61U")
    
    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        logger.error("❌ لم يتم تعيين رمز البوت (BOT_TOKEN)")
        logger.error("الرجاء تعيين متغير البيئة BOT_TOKEN أو تحديثه في الكود")
        return
    
    application = Application.builder().token(BOT_TOKEN).build()
    
    # إضافة معالجات الأوامر
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url))
    application.add_handler(CallbackQueryHandler(button_callback))
    
    # معالج الأخطاء
    application.add_error_handler(error_handler)
    
    # بدء البوت
    logger.info("🚀 جاري بدء البوت...")
    application.run_polling()

if __name__ == '__main__':
    main()


